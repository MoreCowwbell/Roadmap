#!/usr/bin/env python3
"""Deterministic state probe and bookkeeping script for the /roadmap plugin.

Every subcommand prints one JSON object on stdout; failures are
``{"error": "..."}`` with exit code 1. The roadmap's intent lives in
``docs/roadmap/<slug>.md``; everything live is derived from git and ``gh``.

Subcommands
-----------
init        create the state file from a triage JSON
set         set one or more cells on a slice, a gate, or the header
log         append one line to the Log section
handoff     parse one plan's roadmap handoff block
status      derived status of every slice and gate, plus the next command
tick        mark a gate done
map         ASCII and Mermaid maps of trunk, slices and gates
rules       render, check, install or retire the project CLAUDE.md rules section
probe       repo facts for /roadmap:setup (runs before any state file exists)
manifest    derive the manifest sections from the planned slices' handoff blocks
preflight   run preconditions, every check reported
dispatch    which slices to launch now, with worktree, branch, port and base
pr-check    is this slice's PR the one to merge (head, base, state, fork, head oid)
relaunch    restart a slice's lead clock for a cause (stalled counts, at most twice), or pause it
            on a usage limit or for a lead slot
launched    record the Claude Code process that launched a slice's lead (one Log line, or none)
limit       back: record that this session came back from a usage limit (one Log line)
cut-check   is a slice's branch cut complete: merge in progress, branches left, markers, dirty tree
cut         the one writer of a cut's state: --resolving, --question-from, --answer-from, --no-report, --clear,
            --done, --stop
agent       the agent record: start / end write one Log line each (the run's planner, integrator,
            librarian, cut agent, merge-forward); busy holds an agent's watch for up to 120 minutes
watch       watchdog: one stdout line per heartbeat/stale/gone/done event (not JSON)
built       under integrate: pr-check, then write `built <id> at <head sha>` (a slice counts as built for early planning)
recheck     an early plan's re-check: `stands` when no relied-on file changed, else the list (nothing written);
            --verdict rechecked|blocked writes the re-check agent's verdict
kickoff     render a lead, merge-forward, next-session, planner, integrator, librarian, cut
            or re-check kickoff prompt (--prompt-to: into a file, printing the one line that names it);
            read-only, except that a planner of a later wave writes one `early plan` Log line
runfiles    this roadmap's hand-off folder under the data folder: create and print it, or --clear it
report      parse a lead's, planner's, integrator's, librarian's or cut agent's closing report block
            (a reply whose `report:` line names a file in the hand-off folder: that file)
context     get, set or answer one slice's Context block
waves       derive every slice's wave from plan-after (refused once run starts)
screens     each repo slice's settled scope, out-of-scope and open questions
todo        add the triage's slices to TODOS.md, or tick one slice's lines; sync: write the follow-up
            section (after-release tasks) and, with --later-from, the later section (left-over items)
tail        paths: the tail's closing commit, only the paths that exist, and its `git add`
collisions  rename slices whose feature branch already exists (setup)
gates       auto-tick: tick open slice gates whose env key is set in .env; ready: announce newly ready gates;
            later <id>: move an open advisory gate after the release (ready-when status:released)
plan-check  did the planner leave a spec and a plan whose handoff names the slice
baseline    capture the trunk's known test failures, or compare a run's failures against them
integrate   the header wave's integration branch, worktree and merge order, or record its merged PR
worktrees   remove: remove the merged, clean worktrees the state file names (never prune, never --force)
board       start the roadmap board (reused while it answers) or stop it; selftest: start,
            ask and stop a board on a throwaway roadmap (doctor.py)
doctor      is this machine ready for roadmap: every check with its fix (doctor.py)
plugins     the plugins roadmap needs, installed and enabled or not, and nothing else (doctor.py)
settings    show the six settings and where each value came from, or set them (settings.py)
compact-window  write: the compaction window for one model into home's .claude/settings.local.json
            (preflight's `compact window` fix, run after a yes)
marker      write, clear or show the repository's roadmap marker (git config roadmap.open)
locate      the roadmap's slug, status and home, from any checkout of the repository
trunk       push: push the trunk from home; when origin moved, replay this machine's unpushed
            commits onto origin's trunk and push again (never forced)
next        the recovery brief for /roadmap:next: where the roadmap stands, what to do, the one
            command to type and its folder, the board, quiet slices, how to resume
slices      add: more slices and gates for the cut, at status intake
tune        add: a tune round's slices, each tweaking one merged slice
you         render or delete the user's instruction file, docs/roadmap/<slug>.you.md
codex       prompt: write a slice's Codex review prompt; run: run that review as a background job

Environment
-----------
ROADMAP_NO_GH     skip every ``gh`` call (GITSTATE_NO_GH works too)
ROADMAP_NO_FETCH  skip the best-effort ``git fetch origin`` (GITSTATE_NO_FETCH works too)
ROADMAP_REGISTRY  the open-roadmaps registry file (default ``<data dir>/roadmaps.json``)
ROADMAP_NO_BROWSER  `board start` opens no browser tab (every test sets it)
ROADMAP_CODEX_CMD the Codex companion command, split on spaces (default ``node <newest
                  <config dir>/plugins/cache/openai-codex/codex/*/scripts/codex-companion.mjs>``)
ROADMAP_DATA_DIR  roadmap's data folder when ``--data`` is not given (plugin_paths.data_dir)
ROADMAP_PLUGIN_<NAME>  a sibling plugin's folder (tests); else ``claude plugin list --json``
ROADMAP_SETTINGS  a JSON file of settings above every other layer (tests; settings.py)

Global option ``--data <dir>``, before the subcommand: roadmap's data folder (the registry,
the plugin-path cache). Skill documents pass ``--data "${CLAUDE_PLUGIN_DATA}"``.
"""

from __future__ import annotations

import argparse
import http.client
import json
import math
import hashlib
import os
import re
import secrets
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath
from string import Template
from typing import IO, Any, Callable

# --------------------------------------------------------------------------
# gitstate bridge: the roadgit plugin's probe is the single source of git truth
# --------------------------------------------------------------------------

sys.path.insert(0, str(Path(__file__).resolve().parent))

import doctor  # noqa: E402
import settings  # noqa: E402
from plugin_paths import (  # noqa: E402
    PluginMissing, RoadmapError, config_dir, data_dir, data_option, plugin_path, set_data_option, update_fix,
)

# the gitstate API this script is written against; roadgit's gitstate.API_VERSION must equal it
GITSTATE_API = 1
VERSIONS_DIFFER = "roadmap and roadgit are at different versions. Fix: "  # then update_fix


def _load_gitstate(refresh: bool = False) -> Any:
    """gitstate from the roadgit plugin; PluginMissing without it, RoadmapError at another API.
    A cached roadgit folder at another API may be the one from before an update: the plugin
    list is read once more before the versions line is given."""
    script = plugin_path("roadgit", "scripts", "gitstate.py", refresh=refresh)
    if not script.is_file():
        raise PluginMissing("roadgit")
    if refresh:
        sys.modules.pop("gitstate", None)  # the copy from the cached folder
    sys.path.insert(0, str(script.parent))
    import gitstate

    if getattr(gitstate, "API_VERSION", None) != GITSTATE_API:
        if not refresh:
            return _load_gitstate(refresh=True)
        raise RoadmapError(VERSIONS_DIFFER + update_fix("roadgit", "roadmap"))
    return gitstate


# subcommands that need no git and so run even when roadgit is missing or at another version:
# doctor is what says so, plugins is its plugin facts alone, settings is how /roadmap:install
# records the answers, and `memory skills` (that action only) is what it offers for memory
NO_GITSTATE = ("doctor", "plugins", "settings")


def _subcommand(argv: list[str]) -> str:
    """The first word of `argv` that is neither a global option nor its value; `memory skills`
    for that one action of `memory`."""
    words: list[str] = []
    i = 0
    while i < len(argv) and len(words) < 2:
        arg = argv[i]
        if arg in ("--data", "--slug"):
            i += 2
            continue
        if not arg.startswith("-"):
            words.append(arg)
        i += 1
    if words[:2] == ["memory", "skills"]:
        return "memory skills"
    return words[0] if words else ""


if __name__ == "__main__":
    set_data_option(data_option(sys.argv[1:]))  # the plugin-path cache lives in the data folder
try:
    gs = _load_gitstate()
except (PluginMissing, RoadmapError) as _exc:
    if __name__ != "__main__":
        raise  # an importer (roadmap_board.py) prints it the same way
    if _subcommand(sys.argv[1:]) in (*NO_GITSTATE, "memory skills"):
        sys.exit(doctor.cli_without_gitstate(sys.argv[1:], str(_exc)))
    print(str(_exc), file=sys.stderr)
    sys.exit(1)

# This script is the one sanctioned importer of gitstate's private helpers (_git, _git_out,
# _run, _same_path, _ref_exists, _is_ancestor, _env_off, ...).
#
# gitstate's own switches are GITSTATE_NO_GH / GITSTATE_NO_FETCH. Every gh call and every
# fetch made here goes through gh_ready / fetch_origin, which honour the ROADMAP_* switches
# first and then defer to gitstate, so either name turns the call off.


def gh_ready(root: Path) -> bool:
    """gh installed and authenticated, switched off by neither ROADMAP_NO_GH nor GITSTATE_NO_GH."""
    return not gs._env_off("ROADMAP_NO_GH") and gs.gh_available(root)


def fetch_origin(root: Path) -> bool:
    """Best-effort ``git fetch origin``; skipped under ROADMAP_NO_FETCH or GITSTATE_NO_FETCH."""
    return not gs._env_off("ROADMAP_NO_FETCH") and gs.maybe_fetch(root)


# --------------------------------------------------------------------------
# constants
# --------------------------------------------------------------------------

STATE_DIR = "docs/roadmap"
HEADER_KEYS: tuple[str, ...] = (
    "status", "home", "merge-policy", "integration-branch", "concurrency",
    "implementers-per-lead", "stale-after", "wave", "env-template",
    "setup-install", "setup-env-source", "setup-port-base", "setup-checks",
    "preview-url", "board-url", "board-pid", "baseline-failures", "codex", "integration-worktree",
    "approved-repos", "tune-round", "home-created", "owner",
)
# a header key a state file may lack (files written before it existed) and that renders only when it holds a value
OPTIONAL_HEADER_KEYS: tuple[str, ...] = ("owner",)
# `released` is the only terminal status
STATUSES: tuple[str, ...] = ("intake", "setup", "planning", "manifest", "running", "merged", "tuning", "released")
SLICE_COLUMNS: tuple[str, ...] = (
    "id", "title", "lane", "depends-on", "plan-after", "wave", "size", "contract", "codex",
    "description", "model", "tunes", "lead",
    "branch", "worktree", "port", "plan", "pr", "base-sha", "started", "lead-id",
    "relaunches", "blocked",
)
GATE_COLUMNS: tuple[str, ...] = (
    "id", "title", "lane", "owner", "kind", "blocks", "handoff-blocks", "done-when", "ready-when", "ticked",
    "kickoff",
)
# the one table cell that may hold a '|': written as '\|', read back as '|'
PIPE_CELLS: tuple[tuple[str, str], ...] = (("slice", "description"),)
CELL_SPLIT_RE = re.compile(r"(?<!\\)\|")
# one row per other repository a slice works in; the owning repository is not a row
REPO_COLUMNS: tuple[str, ...] = (
    "name", "path", "trunk", "home", "setup-install", "setup-checks", "setup-env-source", "setup-port-base",
)
REPO_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
GATE_KINDS: tuple[str, ...] = ("advisory", "slice", "release")
# `blocks` is what triage/the user wrote; `handoff-blocks` is derived from the plans' handoff
# blocks and rewritten wholesale by every manifest run. Enforcement uses the union.
# free-text sections, in render order; `Context` (State.context) renders between Gates and these
SECTIONS: tuple[str, ...] = (
    "Dependency table", "Shared-file matrix", "Lanes", "Pre-flight checklist",
    "Success criteria", "Flaky", "Tip failures", "Map", "Log",
)
# a section a state file may lack (files written before it existed) and that renders only when it holds lines:
# `## Tip failures`, one `- <40-hex sha> <wave> <k> <id>` line per failing id of a red integration tip line (`integrate tip`
# only); `<k>` numbers the red tip lines at that sha in that wave since the last `tune round` line
OPTIONAL_SECTIONS: tuple[str, ...] = ("Tip failures",)
CONTEXT_LABELS: tuple[str, ...] = ("Settled", "Out", "Open questions", "Answers", "Sit-in")
CONTEXT_MAX_LINES = 8
CONTEXT_HEADING_RE = re.compile(r"^### (\S+)\s*$")
NUMBERED_RE = re.compile(r"^\s*\d+\.\s+")
# a slice builds in this repo (`repo`), in another one (`other:<name>`, a Repos row), or waits (`parked`)
LANE_RE = re.compile(r"^(repo|parked|other:[A-Za-z0-9][A-Za-z0-9_.-]*)$")
LEAD_TYPES = ("agent", "headless")
SIZES = ("S", "M", "L")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
DURATION_RE = re.compile(r"^(?:(\d+)h)?(?:(\d+)m)?$")
# the repo's changelog, when it keeps one: CHANGELOG.md, else AGENT_CHANGELOG.md when it is
# the only one present; roadmap never creates either
CHANGELOG_NAMES: tuple[str, ...] = ("CHANGELOG.md", "AGENT_CHANGELOG.md")
BOOKKEEPING_GLOBS: tuple[str, ...] = (
    "tasks/**", "TODOS.md", *CHANGELOG_NAMES, "docs/roadmap/**", "docs/wiki/**",
)
WIKI_DIR = "docs/wiki"
HEADER_DEFAULTS: dict[str, str] = {
    "status": "setup", "merge-policy": "per-slice", "integration-branch": "none",
    "concurrency": "auto", "implementers-per-lead": "2", "stale-after": "45m", "wave": "1",
    "env-template": "", "setup-install": "", "setup-env-source": "", "setup-port-base": "",
    "setup-checks": "", "preview-url": "", "board-url": "", "board-pid": "",
    "baseline-failures": "", "codex": "on", "integration-worktree": "", "approved-repos": "",
    "tune-round": "0", "home-created": "no", "owner": "",
}
# who runs a roadmap: the `owner` header key is `<installation id> <label>`; the id is this installation's,
# kept in the data folder (or given by the environment), the label is `git config user.name`
INSTALLATION_ENV = "ROADMAP_INSTALLATION"
INSTALLATION_FILE = "installation.json"
INSTALLATION_ENV_RE = re.compile(r"[a-z0-9][a-z0-9-]{3,63}")
INSTALLATION_FILE_RE = re.compile(r"[0-9a-f]{32}")
NOT_OWNER = "roadmap {slug} belongs to {label}: this installation does not run or change it"


# --------------------------------------------------------------------------
# state file
# --------------------------------------------------------------------------


@dataclass
class State:
    slug: str
    header: dict[str, str]
    slices: list[dict[str, str]] = field(default_factory=list)
    gates: list[dict[str, str]] = field(default_factory=list)
    repos: list[dict[str, str]] = field(default_factory=list)
    sections: dict[str, str] = field(default_factory=dict)
    context: dict[str, str] = field(default_factory=dict)  # slice id -> block body, no trailing newline
    path: Path | None = None
    # the Log lines on disk when this state was loaded or last saved (None: never read from a file)
    log_base: list[str] | None = field(default=None, repr=False, compare=False)


def validate_id(value: str) -> str:
    if not ID_RE.match(value or ""):
        raise RoadmapError(f"bad id {value!r}: use lowercase letters, digits and dashes, 1-40 chars")
    return value


def check_lane(value: str) -> str:
    if not LANE_RE.match(value or ""):
        raise RoadmapError(f"lane {value!r}: use repo, parked or other:<repo name>")
    return value


def slice_repo(row: dict[str, str]) -> str:
    """The other repository a slice works in: '' for `repo` and `parked`."""
    lane = row["lane"]
    return lane[len("other:"):] if lane.startswith("other:") else ""


def is_work(row: dict[str, str]) -> bool:
    """Work the run builds: every slice that is not parked, in this repo or another."""
    return row["lane"] != "parked"


def split_list(value: str) -> list[str]:
    value = (value or "").strip()
    if not value or value == "none":
        return []
    return [part.strip() for part in value.split(",") if part.strip()]


def parse_duration(value: str) -> int:
    """Minutes from ``45m``, ``2h``, ``1h30m`` or a bare number of minutes."""
    value = (value or "").strip()
    if value.isdigit():
        return int(value)
    match = DURATION_RE.match(value)
    if not value or not match:
        raise RoadmapError(f"bad duration {value!r}: use 45m, 2h or 1h30m")
    hours, minutes = match.groups()
    return int(hours or 0) * 60 + int(minutes or 0)


def _render_table(columns: tuple[str, ...], rows: list[dict[str, str]]) -> str:
    lines = ["| " + " | ".join(columns) + " |", "|" + "---|" * len(columns)]
    for row in rows:
        lines.append("| " + " | ".join(row.get(col, "").replace("|", "\\|") for col in columns) + " |")
    return "\n".join(lines) + "\n"


def _split_cells(line: str) -> list[str]:
    """A table line's cells: split on every '|' not written as '\\|', which reads back as '|'."""
    body = line.strip()
    body = body[1:] if body.startswith("|") else body
    body = body[:-1] if body.endswith("|") and not body.endswith("\\|") else body
    return [cell.strip().replace("\\|", "|") for cell in CELL_SPLIT_RE.split(body)]


def _parse_table(
    lines: list[tuple[int, str]], columns: tuple[str, ...], source: str, required: bool = False,
) -> list[dict[str, str]]:
    """Every non-blank line of a table section is a table row: an indented row is read, and a
    line that does not start with '|' (a row that lost its leading pipe, stray prose) is
    refused with its line number, never skipped. The header row holds every column, in
    canonical order."""
    rows: list[dict[str, str]] = []
    present: tuple[str, ...] = ()
    for number, raw in lines:
        line = raw.strip()
        if not line:
            continue
        if not line.startswith("|"):
            raise RoadmapError(f"{source}:{number}: not a table row: {raw!r}")
        cells = _split_cells(line)
        if not present:
            unknown = [cell for cell in cells if cell not in columns]
            if unknown or cells != list(columns):
                raise RoadmapError(f"{source}:{number}: unknown or missing columns: {unknown or cells}")
            present = tuple(cells)
            continue
        if all(set(cell) <= set("-: ") for cell in cells):
            continue
        if len(cells) != len(present):
            raise RoadmapError(
                f"{source}:{number}: row has {len(cells)} cells, expected {len(present)} cells"
            )
        rows.append(dict(zip(present, cells)))
    header_seen = bool(present)
    if required and not header_seen:
        raise RoadmapError(f"{source}: table with columns {columns[:3]}... is missing its header row")
    return rows


def parse_state(text: str, source: str = "<text>") -> State:
    """Strict: every header key once, both tables present (headers even when empty), every
    generated section once, ids unique across slices and gates, enums valid, references resolve.
    A hand edit or a merge conflict that drops a table is an error, never an empty roadmap."""
    lines = text.splitlines()
    if not lines or not lines[0].startswith("# Roadmap: "):
        raise RoadmapError(f"{source}:1: first line must be '# Roadmap: <slug>'")
    slug = validate_id(lines[0][len("# Roadmap: "):].strip())
    header: dict[str, str] = {}
    blocks: dict[str, list[tuple[int, str]]] = {}
    current: str | None = None
    for index, line in enumerate(lines[1:], start=2):
        if line.startswith("## "):
            current = line[3:].strip()
            if current in blocks:
                raise RoadmapError(f"{source}:{index}: section '{current}' appears twice")
            blocks[current] = []
            continue
        if current is None:
            if not line.strip():
                continue
            key, sep, value = line.partition(":")
            key = key.strip()
            if not sep or key not in HEADER_KEYS:
                raise RoadmapError(f"{source}:{index}: unknown header line {line!r}")
            if key in header:
                raise RoadmapError(f"{source}:{index}: header key {key!r} appears twice")
            header[key] = value.strip()
        else:
            blocks[current].append((index, line))
    missing_keys = [key for key in HEADER_KEYS if key not in header and key not in OPTIONAL_HEADER_KEYS]
    if missing_keys:
        raise RoadmapError(f"{source}: header missing {missing_keys}")
    header = {key: header.get(key, "") for key in HEADER_KEYS}
    if header["status"] not in STATUSES:
        raise RoadmapError(f"{source}: status {header['status']!r} not in {STATUSES}")
    if header["merge-policy"] not in ("per-slice", "integrate"):
        raise RoadmapError(f"{source}: merge-policy {header['merge-policy']!r}")
    for key in ("implementers-per-lead", "wave"):
        if not header[key].isdigit() or int(header[key]) < 1:
            raise RoadmapError(f"{source}: {key} must be a positive integer, got {header[key]!r}")
    try:
        for key, value in header.items():
            check_enum("header", key, value)
    except RoadmapError as exc:
        raise RoadmapError(f"{source}: {exc}") from None
    parse_duration(header["stale-after"])
    expected = ("Slices", "Gates", "Repos", "Context", *SECTIONS)
    unknown = [name for name in blocks if name not in expected]
    absent = [name for name in expected if name not in blocks and name not in OPTIONAL_SECTIONS]
    if unknown or absent:
        raise RoadmapError(f"{source}: unknown sections {unknown}, missing sections {absent}")
    slices = [
        {col: row.get(col, "") for col in SLICE_COLUMNS}
        for row in _parse_table(blocks["Slices"], SLICE_COLUMNS, source, True)
    ]
    gates = [{col: row.get(col, "") for col in GATE_COLUMNS}
             for row in _parse_table(blocks["Gates"], GATE_COLUMNS, source, True)]
    seen: set[str] = set()
    for row in (*slices, *gates):
        validate_id(row["id"])
        if row["id"] in seen:
            raise RoadmapError(f"{source}: id {row['id']!r} appears twice")
        seen.add(row["id"])
    ids = {row["id"] for row in slices}
    for row in slices:
        try:
            check_lane(row["lane"])
        except RoadmapError as exc:
            raise RoadmapError(f"{source}: slice {row['id']}: {exc}") from None
        if row["lead"] not in LEAD_TYPES:
            raise RoadmapError(f"{source}: slice {row['id']}: lead {row['lead']!r} not in {LEAD_TYPES}")
        try:
            for key, value in row.items():
                check_enum("slice", key, value)
        except RoadmapError as exc:
            raise RoadmapError(f"{source}: slice {row['id']}: {exc}") from None
        if not row["wave"].isdigit() or not row["relaunches"].isdigit():
            raise RoadmapError(f"{source}: slice {row['id']}: wave and relaunches must be integers")
        for dep in (*split_list(row["depends-on"]), *split_list(row["plan-after"]), *split_list(row["tunes"])):
            if dep not in ids:
                raise RoadmapError(f"{source}: slice {row['id']} references unknown slice {dep!r}")
    refuse_parked_deps(slices, where=f"{source}: ")
    for row in gates:
        if row["ticked"] not in ("yes", "no"):
            raise RoadmapError(f"{source}: gate {row['id']}: ticked {row['ticked']!r}")
        try:
            for key, value in row.items():
                check_enum("gate", key, value)
        except RoadmapError as exc:
            raise RoadmapError(f"{source}: gate {row['id']}: {exc}") from None
        for dep in (*split_list(row["blocks"]), *split_list(row["handoff-blocks"])):
            if dep not in ids:
                raise RoadmapError(f"{source}: gate {row['id']} blocks unknown slice {dep!r}")
        for dep in parse_ready_when(row["ready-when"])[1]:
            if dep not in ids:
                raise RoadmapError(f"{source}: gate {row['id']} ready-when names unknown slice {dep!r}")
        try:
            check_released_kind(row)
        except RoadmapError as exc:
            raise RoadmapError(f"{source}: {exc}") from None
    # an empty section is no repos; a section with lines must hold the full header row
    repo_lines = blocks.get("Repos", [])
    repos = [
        {col: row.get(col, "") for col in REPO_COLUMNS}
        for row in _parse_table(repo_lines, REPO_COLUMNS, source, any(line.strip() for _, line in repo_lines))
    ]
    try:
        check_repo_names(repos)
    except RoadmapError as exc:
        raise RoadmapError(f"{source}: {exc}") from None
    sections = {name: "\n".join(line for _, line in blocks.get(name, [])).strip("\n") for name in SECTIONS}
    context = _parse_context_section(blocks.get("Context", []), [row["id"] for row in slices], source)
    return State(
        slug=slug, header=header, slices=slices, gates=gates, repos=repos, sections=sections, context=context,
    )


def check_repo_names(repos: list[dict[str, str]]) -> None:
    seen: set[str] = set()
    for row in repos:
        if not REPO_NAME_RE.match(row["name"]):
            raise RoadmapError(f"repo name {row['name']!r}: use letters, digits, '_', '.' and '-'")
        if row["name"] in seen:
            raise RoadmapError(f"repo {row['name']!r} appears twice")
        seen.add(row["name"])


def _parse_context_section(lines: list[tuple[int, str]], ids: list[str], source: str) -> dict[str, str]:
    """`### <id>` blocks, one per slice at most. Text before the first block, a block for an
    unknown slice and a second block for one id are refused with their line numbers."""
    blocks: dict[str, list[str]] = {}
    current: str | None = None
    for number, line in lines:
        match = CONTEXT_HEADING_RE.match(line)
        if match:
            current = match.group(1)
            if current not in ids:
                raise RoadmapError(f"{source}:{number}: Context block for unknown slice {current!r}")
            if current in blocks:
                raise RoadmapError(f"{source}:{number}: Context block for {current!r} appears twice")
            blocks[current] = []
        elif current is None:
            if line.strip():
                raise RoadmapError(f"{source}:{number}: Context text before the first '### <id>': {line!r}")
        else:
            blocks[current].append(line)
    bodies = {ident: "\n".join(body).strip("\n") for ident, body in blocks.items()}
    return {ident: body for ident, body in bodies.items() if body.strip()}


def check_context(body: str) -> str:
    """A Context block the section can hold: no line that reads as a heading, and at most
    CONTEXT_MAX_LINES non-blank lines before the first `Open questions:`, `Answers:` or
    `Sit-in:` line. The cap is on the Settled/Out context itself, not the appended lists."""
    counted = 0
    counting = True
    for number, line in enumerate(body.splitlines(), start=1):
        if line.strip().startswith("#"):
            raise RoadmapError(
                f"context line {number} {line!r} starts with '#' and would read as a heading; reword it"
            )
        if line.startswith(("Open questions:", "Answers:", "Sit-in:")):
            counting = False
        if counting and line.strip():
            counted += 1
    if counted > CONTEXT_MAX_LINES:
        raise RoadmapError(
            f"context holds {counted} lines before Open questions/Answers/Sit-in;"
            f" keep it to {CONTEXT_MAX_LINES} lines"
        )
    return body


def parse_context_block(body: str) -> dict[str, Any]:
    """The labelled parts of one Context block. A label line starts at column 0 with
    `<Label>:`; a following non-label line belongs to the last label. Lines before the first
    label are ignored."""
    scalars: dict[str, list[str]] = {"Settled": [], "Out": []}
    lists: dict[str, list[str]] = {"Open questions": [], "Answers": []}
    sit_in = False
    label: str | None = None

    def add(text: str) -> None:
        if label in scalars:
            scalars[label].append(text)
        elif label in lists:
            items = lists[label]
            numbered = NUMBERED_RE.match(text)
            if numbered or not items:
                items.append(text[numbered.end():] if numbered else text)
            else:
                items[-1] += " " + text

    for line in body.splitlines():
        head = next((name for name in CONTEXT_LABELS if line.startswith(name + ":")), None)
        text = (line[len(head) + 1:] if head else line).strip()
        if head is not None:
            label = head
            if head == "Sit-in":
                sit_in = text.lower() == "yes"
            elif text and not (head == "Open questions" and text.lower().startswith("none")):
                add(text)
        elif label is not None and text:
            add(text)
    return {
        "settled": " ".join(scalars["Settled"]), "out": " ".join(scalars["Out"]),
        "open_questions": lists["Open questions"], "answers": lists["Answers"], "sit_in": sit_in,
    }


def _context_text(text: str) -> str:
    """File text as a block body: trailing spaces and the blank lines around it dropped."""
    return "\n".join(line.rstrip() for line in text.splitlines()).strip("\n")


def context_answer(body: str, answers: str, sit_in: bool) -> str:
    """Append the answers under the block's one `Answers:` line (added when absent); any
    `Sit-in:` line moves to the end, and `sit_in` makes it `Sit-in: yes`, once."""
    lines = body.splitlines()
    sit_lines = [line for line in lines if line.startswith("Sit-in:")]
    lines = _context_text("\n".join(line for line in lines if not line.startswith("Sit-in:"))).splitlines()
    if not any(line.startswith("Answers:") for line in lines):
        lines.append("Answers:")
    lines.extend("  " + line.strip() for line in answers.splitlines() if line.strip())
    lines.extend(["Sit-in: yes"] if sit_in else sit_lines)
    return check_context("\n".join(lines))


def refuse_parked_deps(
    slices: list[dict[str, str]], deps: dict[str, list[str]] | None = None, where: str = ""
) -> None:
    """A repo slice may not depend on a parked slice: dispatch order skips the parked need, but
    the dependency never merges, so the dependent would sit `queued` forever while preflight
    passes. ``deps`` overrides the rows' `depends-on` (the manifest's merged view)."""
    lanes = {row["id"]: row["lane"] for row in slices}
    for row in slices:
        if not is_work(row):
            continue
        needs = deps.get(row["id"], []) if deps is not None else split_list(row["depends-on"])
        for dep in needs:
            if lanes.get(dep) == "parked":
                raise RoadmapError(
                    f"{where}slice {row['id']} depends on parked slice {dep!r}: a repo slice may not "
                    f"depend on a parked slice; park {row['id']} too or unpark {dep}"
                )


def check_value(kind: str, key: str, value: str) -> str:
    """A value that would break the file: a line break anywhere, a '|' in a table cell."""
    forbidden = ("\n", "\r") if kind == "header" or (kind, key) in PIPE_CELLS else ("|", "\n", "\r")
    if any(char in value for char in forbidden):
        what = "a line break" if kind == "header" else "a '|' or a line break"
        raise RoadmapError(f"{kind} {key}={value!r}: a value may not hold {what}; reword it")
    return value


def check_enum(kind: str, key: str, value: str) -> str:
    """The value rules of the enumerated keys, shared by parse_state and apply_set.
    An empty slice `contract` or `codex` means "use the rule"."""
    allowed: tuple[str, ...] | None = None
    if kind == "header" and key == "status":
        allowed = STATUSES
    elif kind == "header" and key == "codex":
        allowed = ("on", "off")
    elif kind == "header" and key == "home-created":
        allowed = ("yes", "no")
    elif kind == "header" and key == "tune-round":
        if not value.isdigit():
            raise RoadmapError(f"header tune-round={value!r}: a non-negative integer")
    elif kind == "header" and key == "board-pid":
        if value and not value.isdigit():
            raise RoadmapError(f"header board-pid={value!r}: digits or empty")
    elif kind == "header" and key == "concurrency":
        if value != "auto" and (not value.isdigit() or int(value) < 1):
            raise RoadmapError(f"header concurrency={value!r}: auto or a positive integer")
    elif kind == "slice" and key in ("contract", "codex"):
        allowed = ("yes", "no", "")
    elif kind == "gate" and key == "kind":
        allowed = GATE_KINDS
    elif kind == "gate" and key == "lane" and value.startswith("other:"):
        # `other:<repo>` is a slice lane: work in another repository is a slice, never a gate
        raise RoadmapError(f"gate lane={value!r}: other:<repo> is a slice lane; give the gate another lane, such as manual")
    elif kind == "gate" and key == "ready-when":
        return format_ready_when(*parse_ready_when(value))
    if allowed is not None and value not in allowed:
        raise RoadmapError(f"{kind} {key}={value!r} not in {allowed}")
    return value


# --------------------------------------------------------------------------
# gate readiness: the optional `ready-when` column
# --------------------------------------------------------------------------

READY_WHEN_HELP = "empty, merged:<id>[,<id>...], status:merged or status:released"
# the roadmap reached `merged` once it is merged, tuning (a round on top of merged) or released
REACHED_MERGED: tuple[str, ...] = ("merged", "tuning", "released")
GATE_READY_LOG_RE = re.compile(r"^- \d{4}-\d{2}-\d{2} \d{2}:\d{2} gate (\S+) ready$")


def parse_ready_when(value: str) -> tuple[str, list[str]]:
    """("", []) for empty, ("status", []) for `status:merged`, ("released", []) for `status:released`
    (a task done after the release), ("merged", ids) for `merged:<id>[,<id>...]`; anything else is
    refused."""
    text = (value or "").strip()
    if not text:
        return "", []
    if text == "status:merged":
        return "status", []
    if text == "status:released":
        return "released", []
    if text.startswith("merged:"):
        ids = split_list(text[len("merged:"):])
        if ids:
            try:
                return "merged", [validate_id(sid) for sid in ids]
            except RoadmapError:
                pass
    raise RoadmapError(f"gate ready-when={value!r}: {READY_WHEN_HELP}")


def format_ready_when(kind: str, ids: list[str]) -> str:
    return {"": "", "status": "status:merged", "released": "status:released"}.get(kind, "merged:" + ",".join(ids))


def check_released_kind(gate: dict[str, str]) -> None:
    """Only an `advisory` gate may wait for `status:released`: a `slice` gate holds slices the run builds
    before the release, and a `release` gate is the look at the result that comes before it."""
    if parse_ready_when(gate.get("ready-when", ""))[0] != "released":
        return
    if gate.get("kind") == "slice":
        raise RoadmapError(
            f"gate {gate['id']} is kind slice and waits for status:released: a slice gate holds slices the run"
            " builds before the release; for a task after the release use kind=advisory with no blocks,"
            " else give ready-when another value"
        )
    if gate.get("kind") == "release":
        raise RoadmapError(
            f"gate {gate['id']} is kind release and waits for status:released: a release gate is the look at the"
            " result before the release; give it ready-when status:merged or empty, or use kind=advisory for a"
            " task after the release"
        )


def check_ready_when(gate: dict[str, str], slice_ids: set[str] | list[str]) -> None:
    """Every slice a `merged:` value names is a slice of this roadmap, and none of them is a
    slice the gate itself holds (it would wait for a merge it blocks); `status:released` only on an
    `advisory` gate (`check_released_kind`)."""
    check_released_kind(gate)
    kind, ids = parse_ready_when(gate.get("ready-when", ""))
    unknown = [sid for sid in ids if sid not in slice_ids]
    if unknown:
        raise RoadmapError(f"gate {gate['id']} ready-when names unknown slice {unknown[0]!r}")
    held = [sid for sid in ids if sid in split_list(gate.get("blocks", ""))]
    if held:
        raise RoadmapError(f"gate {gate['id']} ready-when waits for {held[0]}, a slice it blocks")


def gate_readiness(
    gate: dict[str, str], merged_ids: set[str], status: str, titles: dict[str, str],
) -> tuple[str, str]:
    """(state, waits_for) of one gate: `done` once ticked; else `ready` or `waiting`. An empty
    `ready-when` is ready at once, except on a `release` gate, which waits for `status:merged`.
    `status:released` is ready only once the roadmap is `released`.
    `waits_for` names the unmerged slices by title, "the merge" or "the release"; empty unless waiting."""
    if gate.get("ticked") == "yes":
        return "done", ""
    kind, ids = parse_ready_when(gate.get("ready-when", ""))
    if not kind and gate.get("kind") == "release":
        kind = "status"
    if kind == "status":
        return ("ready", "") if status in REACHED_MERGED else ("waiting", "the merge")
    if kind == "released":
        return ("ready", "") if status == "released" else ("waiting", "the release")
    missing = [sid for sid in ids if sid not in merged_ids]
    if missing:
        return "waiting", ", ".join(titles.get(sid, sid) for sid in missing)
    return "ready", ""


def gate_states(state: State, merged_ids: set[str]) -> dict[str, tuple[str, str]]:
    titles = {row["id"]: row["title"] for row in state.slices}
    return {g["id"]: gate_readiness(g, merged_ids, state.header["status"], titles) for g in state.gates}


def close_holds(state: State, merged_ids: set[str]) -> list[dict[str, str]]:
    """The user's tasks that hold `/roadmap:done` (message 1), in the Gates section's order; only at `merged`,
    empty at any other status. A task holds when it is the user's, open, of kind `advisory` or `slice`, ready, and
    not one whose slices are all parked (it holds nothing then). A `release` gate is message 2's review check and
    never holds; a `status:released` task is never ready before the release. Only a `slice` gate names slices:
    `check_gate_kind` refuses an `advisory` gate that does."""
    if state.header["status"] != "merged":
        return []
    readiness = gate_states(state, merged_ids)
    parked = {row["id"] for row in state.slices if row["lane"] == "parked"}
    holds: list[dict[str, str]] = []
    for gate in state.gates:
        held = gate_blocks(gate)
        if (gate["owner"] == "user" and gate["ticked"] != "yes" and gate["kind"] in ("advisory", "slice")
                and readiness[gate["id"]][0] == "ready" and not (held and all(sid in parked for sid in held))):
            holds.append(gate)
    return holds


def local_merged_ids(state: State, root: Path) -> set[str]:
    """The slices an open gate's `merged:` value names that are merged into their trunk, read
    from local refs (no fetch, no gh) so a tick or a render stays fast; `status` reads the
    same rule from fresh refs. No gate names a slice: no git call at all."""
    needed = {
        sid for g in state.gates if g["ticked"] != "yes" for sid in parse_ready_when(g.get("ready-when", ""))[1]
    }
    merged: set[str] = set()
    for sid in sorted(needed):
        try:
            run_root, _, trunk_ref = slice_root(state, root, sid)
            row = slice_row(state, sid)
            if trunk_ref and branch_merged(row["branch"] or f"feature/{sid}", row["base-sha"], trunk_ref, run_root):
                merged.add(sid)
        except (RoadmapError, gs.GitStateError, OSError):
            continue
    return merged


def announce_ready_gates(state: State, payload: dict[str, Any]) -> dict[str, Any]:
    """The user's gates `status` reports `ready` that the Log has no `gate <id> ready` line for
    yet: each gets that line now, so a second call returns nothing. `lines` are what the
    orchestrator prints, once each."""
    logged = {m.group(1) for m in map(GATE_READY_LOG_RE.match, state.sections.get("Log", "").splitlines()) if m}
    by_id = {g["id"]: g for g in payload.get("gates", [])}
    fresh = [gate_row(state, gid) for gid in payload.get("gates_ready", []) if gid in by_id and gid not in logged]
    for gate in fresh:
        append_log(state, f"gate {gate['id']} ready")
    you = payload.get("you_path") or you_path(Path(state.header["home"]), state.slug).as_posix()
    return {
        "ready": [{"id": g["id"], "title": g["title"]} for g in fresh],
        "lines": [f"Ready for you now: {g['title']} — {you}" for g in fresh],
    }


def render_state(state: State) -> str:
    out = [f"# Roadmap: {state.slug}", ""]
    out.extend(
        f"{key}: {state.header.get(key, '')}" for key in HEADER_KEYS
        if key not in OPTIONAL_HEADER_KEYS or state.header.get(key, "")
    )
    out.extend(["", "## Slices", "", _render_table(SLICE_COLUMNS, state.slices)])
    out.extend(["## Gates", "", _render_table(GATE_COLUMNS, state.gates)])
    # no other repository, no table: the empty section reads back as no repos
    out.extend(["## Repos", "", _render_table(REPO_COLUMNS, state.repos)] if state.repos else ["## Repos", ""])
    out.extend(["## Context", ""])
    # slice-table order; a block for an id no slice has is still written, so save_state refuses it
    order = [row["id"] for row in state.slices]
    for ident in [*order, *(key for key in state.context if key not in order)]:
        body = state.context.get(ident, "").strip("\n")
        if body.strip():
            out.extend([f"### {ident}", "", body, ""])
    for name in SECTIONS:
        body = state.sections.get(name, "").strip("\n")
        if name in OPTIONAL_SECTIONS and not body:
            continue
        out.extend([f"## {name}", ""])
        if body:
            out.extend([body, ""])
    return "\n".join(out).rstrip("\n") + "\n"


YOU_SUFFIX = ".you.md"


def is_state_name(name: str) -> bool:
    """A roadmap state file's name: `<slug>.md`, never the generated `<slug>.you.md`."""
    return name.endswith(".md") and not name.endswith(YOU_SUFFIX)


def state_files(folder: Path) -> list[Path]:
    """The roadmap state files of a folder. A closed file in a format an older version wrote is
    skipped: it is not open, and this version cannot read it."""
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.glob("*.md") if is_state_name(p.name) and not _closed_old_format(p))


def find_state_file(root: Path, slug: str | None) -> Path:
    folder = root / STATE_DIR
    if slug:
        path = folder / f"{validate_id(slug)}.md"
        if not path.is_file():
            raise RoadmapError(f"no roadmap file at {path}")
        return path
    local = local_roadmaps(root)
    if not local:
        raise RoadmapError(f"no roadmap file under {folder}; run /roadmap:setup first")
    candidates = [item["path"] for item in local]
    if len(local) == 1:
        if local[0]["mine"] or local[0]["status"] == "released":
            return candidates[0]
        raise _no_roadmap_here(root)
    # several: the slug the marker names, else the one open roadmap of this installation's; a teammate's
    # open roadmap beside none of mine is no roadmap here
    marker = marker_read(root)
    if marker is not None:
        named = folder / f"{marker['slug']}.md"
        if named in candidates:
            return named
    open_mine = [item["path"] for item in local if item["mine"] and item["open"]]
    if len(open_mine) == 1:
        return open_mine[0]
    if not open_mine and any(item["open"] for item in local):
        raise _no_roadmap_here(root)
    names = ", ".join(path.stem for path in (open_mine or candidates))
    raise RoadmapError(f"several roadmaps ({names}); pass --slug <slug>")


def _no_roadmap_here(root: Path) -> RoadmapError:
    """`NO_ROADMAP`, or `TAKEN_OVER` while this clone's marker names a roadmap taken over from it (`moved_from_here`)."""
    marker = marker_read(root)
    moved = moved_from_here(root, marker["slug"]) if marker is not None else None
    if marker is not None and moved is not None:
        return RoadmapError(TAKEN_OVER.format(slug=marker["slug"], label=owner_name(*moved)))
    return RoadmapError(NO_ROADMAP)


def local_roadmaps(root: Path) -> list[dict[str, Any]]:
    """The checkout's state files, each sketched (`sketch_roadmap`, never `parse_state`), with `mine`
    (`owns`, asked with `root`) and its `path`. An unreadable file is sketched from no text."""
    found: list[dict[str, Any]] = []
    for path in state_files(root / STATE_DIR):
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, ValueError):
            text = ""
        sketch = sketch_roadmap(text, path.stem)
        found.append({**sketch, "mine": _sketch_mine(sketch, root), "path": path})
    return found


# what a state file written by an older version may lack (its reader was removed): header keys,
# sections and table columns added since; or what it may hold: its status `done` (today's
# `merged`) and a gate lane `other:<repo>` (from before other-repo slices)
OLD_FORMAT_HEADER_KEYS: tuple[str, ...] = (
    "preview-url", "board-url", "board-pid", "baseline-failures", "codex", "integration-worktree",
    "approved-repos", "tune-round", "home-created",
)
OLD_FORMAT_SECTIONS: tuple[str, ...] = ("Repos", "Context", "Flaky")
OLD_FORMAT_COLUMNS: dict[str, tuple[str, ...]] = {
    "Slices": ("codex", "description", "model", "tunes"), "Gates": ("kind", "ready-when"),
}
OLD_FORMAT_REFUSAL = (
    "{path} was written by an older roadmap version, which this version cannot read. Fix: finish"
    " or close that roadmap with the version that wrote it, or move the file out of {folder} to"
    " start a new roadmap."
)


def _sketch(text: str) -> tuple[dict[str, str], dict[str, list[str]]]:
    """A tolerant read of a state file: its header lines and its sections' lines, nothing checked."""
    header: dict[str, str] = {}
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in text.splitlines()[1:]:
        if line.startswith("## "):
            current = line[3:].strip()
            sections.setdefault(current, [])
        elif current is None:
            key, sep, value = line.partition(":")
            if sep:
                header.setdefault(key.strip(), value.strip())
        else:
            sections[current].append(line)
    return header, sections


def old_format(text: str) -> bool:
    """Written by an older roadmap version: a roadmap file that lacks only what those versions
    did not write (`OLD_FORMAT_*`), and lacks the Gates `ready-when` column or has the old
    status `done` or a gate on an `other:<repo>` lane. `ready-when` came last of all those
    additions, so every older format lacks it; a current file that lost some other line (a hand
    edit, a merge conflict) is damage, not an older version."""
    if not text.startswith("# Roadmap: "):
        return False
    header, sections = _sketch(text)
    missing = [("key", k) for k in HEADER_KEYS if k not in header and k not in OPTIONAL_HEADER_KEYS]
    missing += [("section", s) for s in ("Slices", "Gates", "Repos", "Context", *SECTIONS) if s not in sections and s not in OPTIONAL_SECTIONS]
    tables: dict[str, list[list[str]]] = {}
    for name, columns in (("Slices", SLICE_COLUMNS), ("Gates", GATE_COLUMNS)):
        tables[name] = [_split_cells(line) for line in sections.get(name, []) if line.strip().startswith("|")]
        cells = tables[name][0] if tables[name] else list(columns)
        missing += [(name, column) for column in columns if column not in cells]
    known = {("key", k) for k in OLD_FORMAT_HEADER_KEYS} | {("section", s) for s in OLD_FORMAT_SECTIONS}
    known |= {(name, column) for name, columns in OLD_FORMAT_COLUMNS.items() for column in columns}
    gates = tables["Gates"]
    lane = gates[0].index("lane") if gates and "lane" in gates[0] else None
    other_lane = lane is not None and any(len(row) > lane and row[lane].startswith("other:") for row in gates[1:])
    old_sign = ("Gates", "ready-when") in missing or header.get("status") == "done" or other_lane
    return old_sign and all(item in known for item in missing)


SKETCH_SLICE_KEYS: tuple[str, ...] = ("id", "title", "description", "branch", "pr", "plan")


def sketch_roadmap(text: str, slug: str) -> dict[str, Any]:
    """What can be read of a teammate's state file, written by any version: never raises. Unknown
    header keys, sections and columns are skipped; a missing or unknown status, a Slices table
    whose header row is not found, a row with the wrong number of cells, prose in the table, or
    no `## Gates` section after it (a file cut inside its Slices table) flag it `unreadable`."""
    text = text[1:] if text.startswith("\ufeff") else text  # as utf-8-sig: a PowerShell Out-File BOM
    header, sections = _sketch(text)
    unreadable = not text.startswith("# Roadmap: ")
    status = header.get("status", "")
    if status not in STATUSES:
        status, unreadable = "", True
    owner_id, _, label = header.get("owner", "").partition(" ")
    slices: list[dict[str, str]] = []
    columns: list[str] = []
    for line in sections.get("Slices", []):
        if not line.strip():
            continue
        if not line.strip().startswith("|"):
            unreadable = True
            continue
        cells = _split_cells(line)
        if not columns:
            if "id" in cells:
                columns = cells
            else:
                unreadable = True
            continue
        if all(set(cell) <= set("-: ") for cell in cells):
            continue
        row = dict(zip(columns, cells))
        if len(cells) != len(columns) or not ID_RE.match(row.get("id", "")):
            unreadable = True
            continue
        slices.append({key: row.get(key, "") for key in SKETCH_SLICE_KEYS})
    if not columns or "Gates" not in sections:
        unreadable = True
    return {
        "slug": slug, "status": status, "open": status != "released", "owner_id": owner_id.strip(),
        "owner_label": label.strip(), "home": header.get("home", ""), "slices": slices, "unreadable": unreadable,
    }


def _closed_old_format(path: Path) -> bool:
    """An older version's file whose header says `released`: read by its status line alone."""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return False
    if _sketch(text)[0].get("status") != "released":
        return False
    try:
        parse_state(text, str(path))
    except (RoadmapError, ValueError, KeyError):
        return old_format(text)
    return False


def _file_status(path: Path) -> str:
    """A state file's header status; empty when it does not parse (it then counts as open)."""
    try:
        return parse_state(path.read_text(encoding="utf-8-sig"), str(path)).header["status"]
    except (RoadmapError, OSError, ValueError, KeyError):
        return ""


def _sketch_mine(sketch: dict[str, Any], root: Path | None) -> bool:
    """`owns` on a sketch. A file that names no owner and cannot be read is left to the strict parser
    (as before the owner key): whose it is cannot be told, and the parser says what is wrong with it."""
    if not sketch["owner_id"] and sketch["unreadable"]:
        return True
    return owns(sketch["owner_id"], sketch["home"], sketch["slug"], root, closed=sketch["status"] == "released")


def load_state(root: Path, slug: str | None) -> State:
    """This installation's roadmap: a teammate's file is refused (`NotOwnerError`) from its sketch,
    before the strict parser reads it."""
    path = find_state_file(root, slug)
    # utf-8-sig: a file last written by PowerShell's Out-File starts with a BOM
    text = path.read_text(encoding="utf-8-sig")
    sketch = sketch_roadmap(text, path.stem)
    if not _sketch_mine(sketch, root):
        moved = moved_from_here(root, sketch["slug"])
        if moved is not None:
            raise RoadmapError(TAKEN_OVER.format(slug=sketch["slug"], label=owner_name(*moved)))
        label = owner_name(sketch["owner_id"], sketch["owner_label"])
        raise NotOwnerError(NOT_OWNER.format(slug=sketch["slug"], label=label))
    try:
        state = parse_state(text, str(path))
    except RoadmapError as exc:
        if old_format(text):
            refusal = OLD_FORMAT_REFUSAL.format(path=f"{STATE_DIR}/{path.name}", folder=STATE_DIR)
            raise RoadmapError(f"{refusal} The parse error: {exc}") from None
        raise
    state.path = path
    state.log_base = _raw_log_lines(state.sections.get("Log", ""))
    return state


def _write_text(path: Path, text: str, newline: str) -> None:
    """`path.write_text(text, encoding="utf-8", newline=newline)`, which Python 3.9 lacks."""
    with open(path, "w", encoding="utf-8", newline=newline) as handle:
        handle.write(text)


def _raw_log_lines(body: str) -> list[str]:
    return [line for line in body.splitlines() if line.strip()]


def _merge_log_with_disk(state: State) -> None:
    """Called under the state file's lock. When the file on disk still starts with the Log lines this
    state held when it was loaded, another session has only appended since: the saved Log is the disk's
    Log followed by the lines this state appended. A file replaced under us (a checkout) keeps memory."""
    base = state.log_base
    if base is None or state.path is None or not state.path.is_file():
        return
    try:
        disk = parse_state(state.path.read_text(encoding="utf-8-sig"), str(state.path))
    except (RoadmapError, OSError, ValueError):
        return
    mine = _raw_log_lines(state.sections.get("Log", ""))
    on_disk = _raw_log_lines(disk.sections.get("Log", ""))
    if mine[:len(base)] != base or on_disk[:len(base)] != base:
        return
    state.sections["Log"] = "\n".join(on_disk + mine[len(base):])


def _state_lock_path(path: Path) -> Path:
    """The lock of one state file, outside every repository: in the temp folder, named by a hash of the
    file's resolved path, so two sessions saving the same file share it."""
    key = os.path.normcase(path.resolve().as_posix())
    folder = Path(tempfile.gettempdir()) / "roadmap-locks"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / (hashlib.sha1(key.encode("utf-8")).hexdigest() + ".lock")


def _installation_read(path: Path) -> str | None:
    """The id in the installation file; None when it is missing or unreadable."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    ident = data.get("id") if isinstance(data, dict) else None
    return ident if isinstance(ident, str) and INSTALLATION_FILE_RE.fullmatch(ident) else None


def installation_id() -> str:
    """This installation's id: `ROADMAP_INSTALLATION` when set, else the one in the data folder's
    installation file, made once (32 lowercase hex characters) when the file is missing or unreadable.
    The file is written whole beside itself and linked into place, so two first calls at once keep one id."""
    value = os.environ.get(INSTALLATION_ENV, "")
    if value:
        if not INSTALLATION_ENV_RE.fullmatch(value):
            raise RoadmapError(
                f"{INSTALLATION_ENV}={value!r} is not an installation id: use 4 to 64 lowercase letters, digits"
                " and dashes, starting with a letter or a digit"
            )
        return value
    path = data_dir() / INSTALLATION_FILE
    found = _installation_read(path)
    if found:
        return found
    ident = secrets.token_hex(16)  # as uuid.uuid4().hex: 32 random lowercase hex characters
    temp = path.with_name(f"{INSTALLATION_FILE}.{ident}.tmp")
    _write_text(temp, json.dumps({"version": 1, "id": ident}) + "\n", "\n")
    try:
        if path.exists():  # unreadable: replaced
            os.replace(str(temp), str(path))
        else:
            try:
                os.link(str(temp), str(path))
            except FileExistsError:
                pass  # another process made it first: its id is the one
            except OSError:  # a file system without hard links
                os.replace(str(temp), str(path))
    finally:
        temp.unlink(missing_ok=True)
    return _installation_read(path) or ident


def owner_label(root: Path) -> str:
    """`git config user.name` read in `root` (or its nearest existing parent), stripped and on one line;
    the installation id's first 8 characters when it is unset or cannot be read."""
    folder = next((path for path in (root, *root.parents) if path.is_dir()), None)
    name: str | None = None
    if folder is not None:
        try:
            name = gs._git_out(["config", "user.name"], folder)
        except (OSError, gs.GitStateError):
            name = None
    label = (name or "").replace("\r", "").replace("\n", "").strip()
    return label or installation_id()[:8]


def owner_of(state: State) -> tuple[str, str]:
    """`(id, label)` of the `owner` header key; `("", "")` when the key is empty."""
    owner_id, _, label = state.header.get("owner", "").strip().partition(" ")
    return owner_id, label.strip()


def owns(owner_id: str, home: str, slug: str, root: Path | None, closed: bool = False) -> bool:
    """Whether this installation runs the roadmap `slug` whose owner id and home are these. A file that
    names an id is this installation's only when the id is its own. A file without one (from before
    the key) is adopted outside a git checkout. In the checkout `root` it is adopted only when its home
    folder exists, and then when the marker names it, or when `root` is the home itself. When `root` is
    the home, an open roadmap also needs one more sign that it is this installation's: origin does not
    hold the file (`_origin_holds`), or this installation's registry lists it with this home
    (`_registry_lists`). A file origin holds may have come from a teammate whose checkout has the same
    path, and a teammate has neither this clone's marker nor this installation's registry. A `closed`
    roadmap (`released`) needs no such sign: nobody runs it, and its close cleared the marker and the
    registry entry. Neither the marker nor the registry entry counts while a takeover from another machine that
    wrote them has not landed here (`_takeover_unlanded`): the skill's undo puts the old owner's file back beside
    them. Two clones on one machine never both adopt it."""
    if owner_id:
        return owner_id == installation_id()
    if root is None:
        return True
    try:
        if _marker_config(root) is None:
            return True
    except (OSError, gs.GitStateError):
        return True
    if not home or not Path(home).is_dir():
        return False
    unlanded = _takeover_unlanded(root, slug, owner_id)
    marker = marker_read(root)
    if marker is not None and marker["slug"] == slug and not unlanded:
        return True
    if not gs._same_path(Path(home), root):
        return False
    return closed or (not unlanded and _registry_lists(root, slug, home)) or not _origin_holds(root, slug)


def _takeover_unlanded(root: Path, slug: str, owner_id: str | None) -> bool:
    """Whether this installation's tracking of the roadmap `slug` (the marker and the registry entry) was written by
    a takeover from another machine that has not landed here. Such a takeover records in the registry entry whom it
    took the roadmap from (`taken_from`: the old owner id, or `none`). It has not landed while the state file still
    names that owner: `owner_id`, the file's owner id, equals the record (an empty one for `none`). The skill's undo
    of a takeover commit leaves the marker and the entry; the file is the old owner's again. A later tracking
    rebuilds the entry without the record. No file (`owner_id` None), and a registry that cannot be read, read as
    no record."""
    if owner_id is None:
        return False
    try:
        repo = _main_repo_name(root)
        return any(
            entry.get("repo") == repo and entry.get("slug") == slug and entry.get("taken_from") == (owner_id or "none")
            for entry in registry_list()
        )
    except (RoadmapError, OSError, ValueError, gs.GitStateError):
        return False


def _registry_lists(root: Path, slug: str, home: str | None = None) -> bool:
    """Whether this installation's registry lists the roadmap `slug` for the repository of `root`, and with
    `home` when one is given. A registry that cannot be read reads as not listed."""
    try:
        repo = _main_repo_name(root)
        return any(
            entry.get("repo") == repo and entry.get("slug") == slug
            and (home is None or gs._same_path(Path(str(entry.get("home"))), Path(home)))
            for entry in registry_list()
        )
    except (RoadmapError, OSError, ValueError, gs.GitStateError):
        return False


def _origin_holds(root: Path, slug: str) -> bool:
    """Whether origin holds `docs/roadmap/<slug>.md` on the tip of a trunk it may live on: the configured
    `roadmap.trunk`, `dev`, the main branch, and the branch checked out here (a fresh clone has no
    `roadmap.trunk`, and its trunk may have another name). Read from the remote refs as they stand: no fetch. No
    origin, and any git failure, read as not held."""
    try:
        if not gs.has_origin(root):
            return False
        names = (
            gs._git_out(["config", "--get", gs.TRUNK_CONFIG_KEY], root), "dev", gs.detect_main_branch(root),
            gs.current_branch(root),
        )
        for name in dict.fromkeys(name for name in names if name):
            ref = f"refs/remotes/origin/{name}:{STATE_DIR}/{slug}.md"
            if gs._git(["cat-file", "-e", ref], root).returncode == 0:
                return True
    except (OSError, gs.GitStateError):
        return False
    return False


def taken_over_here(slug: str, root: Path | None) -> tuple[str, str] | None:
    """`taken_over` for the roadmap `slug` on the trunk of the checkout `root` (`roadmap.trunk`, else the main
    branch), read from the refs as they stand: no fetch. None outside a git checkout, when the trunk or
    `origin/<trunk>` is missing, when both point at one commit (nothing to tell apart), and on any git failure."""
    if root is None or not root.is_dir():
        return None
    try:
        trunk = gs._git_out(["config", "--get", gs.TRUNK_CONFIG_KEY], root) or gs.detect_main_branch(root)
        if not trunk:
            return None
        heads = gs._git_out(["rev-parse", "--verify", "--quiet", f"refs/heads/{trunk}"], root)
        theirs = gs._git_out(["rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{trunk}"], root)
    except (OSError, gs.GitStateError):
        return None
    if not heads or not theirs or heads == theirs:
        return None
    return taken_over(root, trunk, slug)


def moved_from_here(root: Path, slug: str) -> tuple[str, str] | None:
    """The owner `(id, label)` of the roadmap `slug` when it was taken over from this clone and this clone has
    pulled it since. The marker names `slug`, and the state file (at the marker's home, else here) names another
    installation's id. Then it was taken from here when the file names another home than the marker's, or when
    any `takeover: from <old> to <new>` Log line names this installation as `<old>`, also after later takeovers
    by others (`_taken_from_this_installation`). Two machines can hold one checkout path, so the home alone
    cannot tell. A roadmap from before the owner key was taken `from none`: it was taken from here when this
    installation's registry still lists it for this repository. None otherwise: a lost id keeps its home, and a
    new id is never the `<old>` of a Log line nor holds the old registry."""
    marker = marker_read(root)
    if marker is None or marker["slug"] != slug:
        return None
    for folder in (Path(marker["home"]), root):
        path = folder / STATE_DIR / f"{slug}.md"
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, ValueError):
            return None
        sketch = sketch_roadmap(text, slug)
        owner_id = sketch["owner_id"]
        if not owner_id or owner_id == installation_id():
            return None
        moved = sketch["home"] and not gs._same_path(Path(sketch["home"]), Path(marker["home"]))
        if moved or _taken_from_this_installation(text, root, slug):
            return owner_id, sketch["owner_label"]
        return None
    return None


def _taken_from_this_installation(text: str, root: Path, slug: str) -> bool:
    """Some takeover Log line of the state file took the roadmap `slug` from this installation: its `<old>` is
    this installation's id, or `none` while this installation's registry still lists `slug` for this
    repository. Any line counts, not only the last: had this installation taken the roadmap back since, it
    would own it now. The Log is read with `_sketch`, never `parse_state`."""
    me = installation_id()
    listed: bool | None = None
    for line in _sketch(text)[1].get("Log", []):
        taken = TAKEOVER_LOG_RE.match(line.strip())
        if taken is None:
            continue
        if taken.group(2) == me:
            return True
        if taken.group(2) == "none":
            if listed is None:
                listed = _registry_lists(root, slug)
            if listed:
                return True
    return False


def is_mine(state: State, root: Path | None = None) -> bool:
    """`owns` on the state's values, and not taken over: origin's trunk does not name another owner since this
    machine's copy (`taken_over_here`, asked only of a roadmap `owns` gives to this installation)."""
    closed = state.header.get("status") == "released"
    if not owns(owner_of(state)[0], state.header.get("home", ""), state.slug, root, closed=closed):
        return False
    return taken_over_here(state.slug, root) is None


class NotOwnerError(RoadmapError):
    """A command asked for a roadmap this installation does not own (`NOT_OWNER`)."""


def owner_name(owner_id: str, label: str) -> str:
    """How a roadmap's owner is named in a message: the label, else the id's first 8 characters."""
    return label or owner_id[:8] or "another installation"


def _not_owner(state: State) -> NotOwnerError:
    return NotOwnerError(NOT_OWNER.format(slug=state.slug, label=owner_name(*owner_of(state))))


class state_lock:  # noqa: N801 - used as a function: `with state_lock(path) as held:`
    """The lock of one state file (`_state_lock_path`), as a context manager that gives whether it is held.
    One that cannot be had (an unwritable temp folder, a lock still busy after the wait) gives False and
    holds nothing: `save_state` then writes without it, `trunk_push` refuses to replay. Locks are per
    open file, also within one process: nothing under it may call `save_state` on the same file."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.fd: int | None = None

    def __enter__(self) -> bool:
        try:
            self.fd = os.open(str(_state_lock_path(self.path)), os.O_RDWR | os.O_CREAT, 0o644)
            _lock_file(self.fd, "state file")
        except (OSError, RoadmapError):
            if self.fd is not None:
                os.close(self.fd)
                self.fd = None
            return False
        return True

    def __exit__(self, *exc: object) -> None:
        if self.fd is not None:
            try:
                _unlock_file(self.fd)
            finally:
                os.close(self.fd)
                self.fd = None


def save_state(state: State, takeover: bool = False) -> None:
    """Write only what the next command can read back: the rendered text is parsed first, and
    a refusal leaves the file on disk as it was. Written without a BOM. Under a lock beside the file,
    a Log line another session appended since this state was loaded is kept (see `_merge_log_with_disk`);
    every other section is the last writer's. A teammate's roadmap is refused unless `takeover`. A file
    of mine without the `owner` key (from before it) never gets it here: the released script refuses a
    header line it does not know, and agents started before an update still read the file with it."""
    if state.path is None:
        raise RoadmapError("state has no path")
    owner_id = owner_of(state)[0]
    # the checkout that holds `<root>/docs/roadmap/<slug>.md`, asked only of a file without an owner
    depth = len(PurePosixPath(STATE_DIR).parts)
    root = state.path.parents[depth] if not owner_id and len(state.path.parents) > depth else None
    closed = state.header.get("status") == "released"
    if not takeover and not owns(owner_id, state.header.get("home", ""), state.slug, root, closed=closed):
        raise _not_owner(state)
    state.path.parent.mkdir(parents=True, exist_ok=True)
    # the lock only protects the merge: when it cannot be had (an unwritable temp folder, a busy lock)
    # the save goes ahead without it, as it did before the lock existed
    with state_lock(state.path):
        merged_from = state.sections.get("Log", "")
        _merge_log_with_disk(state)
        try:
            text = render_state(state)
            parse_state(text, str(state.path))
        except RoadmapError:
            state.sections["Log"] = merged_from
            raise
        _write_text(state.path, text, "\n")
        state.log_base = _raw_log_lines(state.sections.get("Log", ""))


def slice_row(state: State, slice_id: str) -> dict[str, str]:
    for row in state.slices:
        if row["id"] == slice_id:
            return row
    raise RoadmapError(f"no slice {slice_id!r} (have {[r['id'] for r in state.slices]})")


def gate_row(state: State, gate_id: str) -> dict[str, str]:
    for row in state.gates:
        if row["id"] == gate_id:
            return row
    raise RoadmapError(f"no gate {gate_id!r} (have {[r['id'] for r in state.gates]})")


def gate_blocks(gate: dict[str, str]) -> list[str]:
    """Every slice this gate holds: the triage list plus the handoff-derived list."""
    return list(dict.fromkeys(split_list(gate["blocks"]) + split_list(gate.get("handoff-blocks", ""))))


def repo_row(state: State, name: str) -> dict[str, str]:
    for row in state.repos:
        if row["name"] == name:
            return row
    raise RoadmapError(f"no repo {name!r} in ## Repos (have {[r['name'] for r in state.repos]}); run repos add {name}")


def check_gate_kind(gate: dict[str, str]) -> None:
    """A gate that names a slice holds it: kind `advisory` is for a gate that names none."""
    held = gate_blocks(gate)
    if gate["kind"] == "advisory" and held:
        raise RoadmapError(
            f"gate {gate['id']} is kind advisory but names {', '.join(held)}: advisory gates hold nothing;"
            " use kind=slice, or clear blocks and handoff-blocks"
        )


LINE_BREAKS = "\n\r\v\f\x1c\x1d\x1e\x85\u2028\u2029"


def is_one_line(text: str) -> bool:
    """True when no reader that splits with `str.splitlines()` sees a line break in `text`."""
    return len(text.splitlines()) <= 1 and not any(ch in text for ch in LINE_BREAKS)


def append_log(state: State, text: str, now: datetime | None = None) -> None:
    if not is_one_line(text):
        raise RoadmapError("log: the text holds a line break; a Log line is one line")
    stamp = (now or datetime.now()).strftime("%Y-%m-%d %H:%M")
    body = state.sections.get("Log", "").rstrip("\n")
    state.sections["Log"] = (body + "\n" if body else "") + f"- {stamp} {text}"


# --------------------------------------------------------------------------
# the Log's stores: the go switch, the roadmap's models, a gate's "look at" link
# --------------------------------------------------------------------------
# Each is a dated line in the Log (no header key, no column, no second file), written by one
# subcommand that checks its value. The last matching line in the file wins, not the newest
# stamp; a line that does not parse is ignored. Every pattern is anchored on the text after the
# `- YYYY-MM-DD HH:MM ` stamp.

LOG_STAMP = r"^- (\d{4}-\d{2}-\d{2} \d{2}:\d{2}) "
GO_LOG_RE = re.compile(LOG_STAMP + r"go: (?:on section=(planning|run)|off)$")
GO_TOOK_LOG_RE = re.compile(LOG_STAMP + r"go took: (\S.*)$")
# a takeover's line (`takeover`): the old owner's id (`none` for a file from before the owner key), the new one's
TAKEOVER_LOG_RE = re.compile(LOG_STAMP + r"takeover: from (\S+) to (\S+)$")
MODELS_LOG_RE = re.compile(
    LOG_STAMP + r"models: (?:top=(" + "|".join(settings.TIER_ALIASES) + r") builder=("
    + "|".join(settings.TIER_ALIASES) + r")|machine)$"
)
LOOK_AT_LOG_RE = re.compile(LOG_STAMP + r"look-at ([a-z0-9][a-z0-9-]*): (\S.*)$")
# `launched <id>`: the Claude Code process (pid, start in whole seconds) that launched a slice's lead
LAUNCHED_LOG_RE = re.compile(LOG_STAMP + r"lead ([a-z0-9][a-z0-9-]*) launched: by=(\d+)@(\d+)$")
# `limit back`: this roadmap's session came back from a usage limit (the stamp is the moment)
LIMIT_BACK_LOG_RE = re.compile(LOG_STAMP + r"limit: session back$")
# `go spoken [--end]`: a go the user gave in plain words, by the Claude Code process it was given to
# (`unknown` when that process cannot be found), and its end
GO_SPOKEN_LOG_RE = re.compile(LOG_STAMP + r"go: spoken (?:by=(\d+@\d+|unknown)|(end))$")
# `cut <id> --answer-from <file>`: the owner's answer to the slice's cut question
CUT_ANSWER_LOG_RE = re.compile(LOG_STAMP + r"cut (\S+) answer: (\S.*)$")
# `mark <name> [--value <text>]`: a step done once that a re-entry must not repeat (MARK_NAMES; the wave
# form `memory-w<N>` by pattern)
MARK_NAMES: tuple[str, ...] = ("smoke-start", "memory-w<N>", "tail-changelog", "tail-note")
MARK_NAME_RE = re.compile(r"^(?:smoke-start|memory-w[1-9]\d*|tail-changelog|tail-note)$")
MARK_LOG_RE = re.compile(LOG_STAMP + r"mark (smoke-start|memory-w[1-9]\d*|tail-changelog|tail-note): (\S.*)$")
# `report` of a lead report with a `- flaky:` line: the test ids it names (`none` clears them)
FLAKY_LOG_RE = re.compile(LOG_STAMP + r"flaky ([a-z0-9][a-z0-9-]*): (\S.*)$")
# the first words of the lines above: `log` never writes a line that starts like one. `agent ` and
# `integration ` are the agent record's and the integration steps' (`agent start|end`, `integrate`);
# `tune round ` is `tune add`'s, and resets the agent records; `wave <N> integration blocked:` is the old end line
# of an integrator, still read (it closes a record) and no longer written; `lead <id> launched:` is `launched`'s;
# `limit:` is `limit back`'s; `cut <id> answer:` is `cut --answer-from`'s (`go: spoken` is under `go:`);
# `mark <name>:` is `mark`'s; `baseline reused ` is `baseline reuse`'s, `baseline:` is `baseline`'s; `flaky <id>:` is `report`'s; `codex <id>:` and `codex failed <id>:` are `report`'s;
# `close facts:` is `close facts`'s
LOG_RESERVED_RE = re.compile(
    r"^\s*(?:go:|go took:|models:|look-at |agent |integration |tune round |wave \d+ integration blocked:"
    r"|lead \S+ launched:|limit:|cut \S+ answer:"
    r"|codex (?:failed )?[a-z0-9][a-z0-9-]*:|mark (?:smoke-start|memory-w\d+|tail-changelog|tail-note):|flaky [a-z0-9][a-z0-9-]*:"
    r"|baseline reused |baseline: |built |early plan |close facts:)"
)
# `built <id> at <head sha>`: `built`'s line; free text never matches it (`slice_built` reads it)
BUILT_LOG_RE = re.compile(LOG_STAMP + r"built ([a-z0-9][a-z0-9-]*) at ([0-9a-f]{40})$")
# `early plan <id>: trunk <sha>, <slice> <sha>[, ...]`: `kickoff planner`'s line for a slice of a later wave, the
# full heads its planner read (`early_plan_reads` reads it); free text never matches it (`log` refuses `early plan `)
EARLY_PLAN_LOG_RE = re.compile(
    LOG_STAMP + r"early plan ([a-z0-9][a-z0-9-]*): trunk ([0-9a-f]{40})((?:, [a-z0-9][a-z0-9-]* [0-9a-f]{40})+)$"
)
# `early plan <id>: stands|rechecked|blocked`: `recheck`'s verdict line; it counts for the last read line only when it
# is written after it (a later read line, a restarted planner's, reopens the re-check)
EARLY_PLAN_VERDICT_RE = re.compile(LOG_STAMP + r"early plan ([a-z0-9][a-z0-9-]*): (stands|rechecked|blocked)$")
# a free value (a link, an answer go took) never holds what a reader looks inside a line for:
# `status=` (the board's close date), a removal record (the worktree removal's own line)
FREE_VALUE_FORBIDDEN_RE = re.compile(r"status=|removed worktree \S")
REMOVED_LOG_RE = re.compile(r"^- \d{4}-\d{2}-\d{2} \d{2}:\d{2} removed worktree (.+)$")
LOOK_AT_NONE = "none"


def check_log_text(text: str) -> str:
    """The text of a free `log` line, or RoadmapError: one line, and none that starts like a store line."""
    if not is_one_line(text):
        raise RoadmapError("log: the text holds a newline; a Log line is one line, so write one line per `log` call")
    if LOG_RESERVED_RE.match(text):
        raise RoadmapError(
            "log: the text starts like a line a subcommand owns (go:, go took:, models:, look-at, agent,"
            " integration, baseline reused, baseline:, tune round, lead <id> launched:, limit:, cut <id> answer:, mark <name>:, flaky <id>:, codex <id>:, codex failed <id>:, built, early plan, close facts:); use"
            " `go`, `models`, `agent`, `launched`, `limit back`, `cut --answer-from`, `mark`, `built`, `kickoff planner`, `close facts` or the report's look-at or"
            " flaky line, or word the entry differently"
        )
    return text


def read_from_file(cwd: Path, source: str, what: str) -> str:
    """The text of a `--from` style file (relative to `cwd`), stripped of the whitespace around it: an agent's
    words reach the tool by file, never inside a quoted shell argument (rules.md rule 9). The caller checks the
    text as it checks the same value given on the command line. A missing, unreadable or empty file is refused."""
    path = Path(source)
    path = path if path.is_absolute() else cwd / path
    try:
        text = path.read_text(encoding="utf-8-sig").strip()
    except (OSError, UnicodeDecodeError) as exc:
        raise RoadmapError(f"{what}: cannot read {path.as_posix()}: {exc}") from None
    if not text:
        raise RoadmapError(f"{what}: {path.as_posix()} is empty")
    return text


def clean_agent_text(text: str) -> str:
    """An agent's prose for a file form (`set slice --blocked-from`, `log --from`): often several lines, and a
    refusal would stop the run the moment a slice is blocked, so it is cleaned instead, by the rule of a reply's
    concerns (`neutralise_report_text`: whitespace runs to one space, cut at AGENT_REPORT_MAX), with each `|`
    made `/` so a table cell stays whole. The command-line forms stay strict."""
    return neutralise_report_text(text.replace("|", "/"))


def check_free_value(value: str, what: str) -> str:
    """A link or an answer for a store line, stripped, or RoadmapError: not empty, one line, and holding
    nothing a reader of the Log takes for its own (`status=`, a `removed worktree <path>` record)."""
    text = value.strip()
    if not text:
        raise RoadmapError(f"{what}: the value is empty")
    if not is_one_line(text):
        raise RoadmapError(f"{what}: the value holds a newline; give one line")
    found = FREE_VALUE_FORBIDDEN_RE.search(text)
    if found:
        raise RoadmapError(
            f"{what}: the value holds {found.group(0).strip()!r}, which a reader of the Log takes for its own line;"
            " reword it"
        )
    return text


def go_section_of(status: str) -> str | None:
    """The section a roadmap status belongs to for the standing go: `planning` (intake, setup, planning,
    manifest, tuning), `run` (running), else None (merged, released: nothing for go to answer)."""
    if status in ("intake", "setup", "planning", "manifest", "tuning"):
        return "planning"
    if status == "running":
        return "run"
    return None


def _log_lines(state: State) -> list[str]:
    return [line.strip() for line in state.sections.get("Log", "").splitlines() if line.strip()]


def go_line(state: State) -> dict[str, Any] | None:
    """The last `go: on section=<s>` / `go: off` line: {on, section, since} (since is its stamp), else None."""
    for line in reversed(_log_lines(state)):
        match = GO_LOG_RE.match(line)
        if match is not None:
            section = match.group(2)
            return {"on": section is not None, "section": section, "since": match.group(1)}
    return None


def standing_go(state: State, status: str | None = None) -> dict[str, Any]:
    """{on, section, since}: go is on only while the last go line says on and its section is the one
    the roadmap's status is in now (a status edited by hand writes no `go: off`)."""
    last = go_line(state)
    now = go_section_of(status if status is not None else state.header["status"])
    if last is None or not last["on"] or now is None or last["section"] != now:
        return {"on": False, "section": None, "since": None}
    return dict(last)


def go_took(state: State) -> list[str]:
    """The `go took:` texts after the last `go: on` line, in file order, whether or not a `go: off` follows."""
    took: list[str] = []
    for line in _log_lines(state):
        match = GO_LOG_RE.match(line)
        if match is not None and match.group(2) is not None:
            took = []
            continue
        match = GO_TOOK_LOG_RE.match(line)
        if match is not None:
            took.append(match.group(2))
    return took


GO_TOOK_MAX = 300  # an answer go took: one line, at most this many characters
GO_TAKE_CUT_RE = re.compile(LOG_STAMP + r"go took: cut (\S+) ([^\s:]+): (.*)$")
GO_MOVED_SENTENCES = {
    "merged": "The roadmap is merged: there is nothing left for go to answer. Looking at the result is yours.",
    "released": "The roadmap is released: there is nothing left for go to answer.",
}


def set_status(state: State, new: str) -> None:
    """The one place the roadmap's status changes. A go that is on for a section ends in the same save
    that moves the status into another section (or to merged, released): it writes `go: off` first."""
    last = standing_go(state)
    if last["on"] and go_section_of(new) != last["section"]:
        append_log(state, "go: off")
    state.header["status"] = new


def go_on(state: State) -> dict[str, Any]:
    """`go on`: the go switch for the section the status is in. Refused at merged and released.
    Asked while go is already on for this section it writes nothing (the answers taken stay listed)."""
    status = state.header["status"]
    section = go_section_of(status)
    if section is None:
        raise RoadmapError(GO_MOVED_SENTENCES.get(status, f"The roadmap is {status}: there is nothing for go to answer."))
    if not standing_go(state)["on"]:
        append_log(state, f"go: on section={section}")
    return {"standing_go": standing_go(state), "section": section, "status": status}


def go_off(state: State) -> dict[str, Any]:
    """`go off`: writes `go: off` when the last go line says on (even a stale one); otherwise nothing."""
    last = go_line(state)
    was_on = last is not None and last["on"]
    if was_on:
        append_log(state, "go: off")
    return {"standing_go": standing_go(state), "was_on": was_on}


def go_show(state: State) -> dict[str, Any]:
    """`go show`: the standing go, the answers taken since the last `go: on` and the section that line named
    (`section_of_took`: the answers belong to that section only)."""
    section: str | None = None
    for line in _log_lines(state):
        match = GO_LOG_RE.match(line)
        if match is not None and match.group(2) is not None:
            section = match.group(2)
    return {"standing_go": standing_go(state), "took": go_took(state), "section_of_took": section}


def spoken_go_by(state: State) -> str | None:
    """Who the open go given in plain words is by (`<pid>@<start>` or `unknown`): the last `go: spoken by=`
    line when no `go: spoken end` and no `go: off` follows it, else None. It is not the section's go:
    `go: on` lines neither open nor close it."""
    by: str | None = None
    for line in _log_lines(state):
        match = GO_SPOKEN_LOG_RE.match(line)
        if match is not None:
            by = match.group(2)  # None on `go: spoken end`
            continue
        match = GO_LOG_RE.match(line)
        if match is not None and match.group(2) is None:
            by = None
    return by


def spoken_go_of(by: str | None, snapshot: ProcessSnapshot | None) -> bool:
    """True when `by` (from `spoken_go_by`) is this process's identity in `snapshot`; False for no line,
    `unknown`, another process, or a list that was not read."""
    return by is not None and by != "unknown" and snapshot is not None and same_identity(launcher_identity(snapshot), by)


def go_spoken(state: State, end: bool = False) -> dict[str, Any]:
    """`go spoken`: writes `go: spoken by=<identity>` (`unknown` when this process's Claude Code process
    cannot be found), nothing when one by this process is open already. `go spoken --end`: writes
    `go: spoken end` when a `go: spoken by=` line is open, otherwise nothing. Neither touches the
    section's go (`go on`): `standing_go` shows them as `spoken` only. One process list per call."""
    by = spoken_go_by(state)
    if end:
        logged = by is not None
        if logged:
            append_log(state, "go: spoken end")
        return {"logged": logged, "standing_go": {**standing_go(state), "spoken": False}}
    snapshot = _process_snapshot(set())
    identity = (launcher_identity(snapshot) if snapshot is not None else None) or "unknown"
    logged = not (identity != "unknown" and same_identity(by, identity))
    if logged:
        append_log(state, f"go: spoken by={identity}")
    return {"by": identity, "logged": logged, "standing_go": {**standing_go(state), "spoken": identity != "unknown"}}


def go_record(state: State, text: str) -> dict[str, Any]:
    """`go took --from <file>`: one answer, appended as `go took: <text>`. Refused while go is off."""
    if not standing_go(state)["on"]:
        raise RoadmapError("go took: go is not on for this section, so there is nothing to record")
    answer = check_free_value(text, "go took")
    if answer.startswith("cut "):
        raise RoadmapError("go took: an answer that starts with `cut ` is written only by `go take-cut`; reword it")
    if len(answer) > GO_TOOK_MAX:
        raise RoadmapError(f"go took: the answer is one line of at most {GO_TOOK_MAX} characters")
    append_log(state, f"go took: {answer}")
    return {"logged": f"go took: {answer}", "took": go_took(state)}


def go_take_cut(state: State, slice_id: str) -> dict[str, Any]:
    """`go take-cut <id>`: whether go answers this slice's cut question with its recommendation.
    True only while go is on for the run and the row's blocked cell is a `cut conflict:` question.
    The take is one Log line (`go took: cut <id> <branch>: <recommended>`), written once: asked again
    while no `cut --resolving` start for that branch follows it, it is true again with no second line
    (`logged` false); once a start follows, the same conflict's next question is the owner's, whatever
    `go: on` lines come after (a take counts once per conflict)."""

    def no(reason: str) -> dict[str, Any]:
        return {"taken": False, "id": slice_id, "reason": reason}

    standing = standing_go(state)
    if not standing["on"]:
        return no("go is off")
    if standing["section"] != "run":
        return no("go is on for planning, not for the run")
    row = next((r for r in state.slices if r["id"] == slice_id), None)
    if row is None:
        return no(f"no slice {slice_id!r}")
    cut = cut_of(row["blocked"])
    if cut is None or cut["state"] != "question":
        return no("the slice's block is not a cut question")
    branch, recommended = cut["branch"], cut["recommended"]
    try:
        check_free_value(recommended, "go take-cut")
    except RoadmapError as exc:
        return no(f"the recommendation cannot be logged ({exc}); the question is the owner's")
    # the last take for this slice and branch since the last `go: on` (`taken_at`), and the first take
    # whatever `go: on` lines came since (`first_take`): a take counts once per conflict
    taken_at: int | None = None
    first_take: int | None = None
    lines = _log_lines(state)
    for number, line in enumerate(lines):
        match = GO_LOG_RE.match(line)
        if match is not None and match.group(2) is not None:
            taken_at = None
            continue
        match = GO_TAKE_CUT_RE.match(line)
        if match is not None and match.group(2) == slice_id and match.group(3) == branch:
            taken_at = number
            if first_take is None:
                first_take = number
    result: dict[str, Any] = {
        "taken": True, "id": slice_id, "branch": branch, "question": cut["question"], "recommended": recommended,
    }
    # a start after a take in any earlier go window: the same conflict's next question is the owner's
    for line in lines[(first_take if first_take is not None else len(lines)) + 1:]:
        match = CUT_LOG_RE.match(line)
        if match is not None and match.group(1) == slice_id and match.group(2).startswith(f"resolving {branch} ("):
            return no("go already answered this conflict once and the cut has started again: the question is the owner's")
    if taken_at is None:
        append_log(state, f"go took: cut {slice_id} {branch}: {recommended}")
        return {**result, "logged": True}
    return {**result, "logged": False}


def machine_models() -> dict[str, Any]:
    """The two tiers the machine's settings name: {top, builder, source: "machine"}."""
    values = settings.load_settings()
    return {"top": settings._tier(values, "top"), "builder": settings._tier(values, "builder"), "source": "machine"}


def roadmap_models(state: State) -> dict[str, Any]:
    """The roadmap's tiers from its last `models:` line ({top, builder, source: "roadmap"}); the machine's
    when there is none or the last says `machine`."""
    for line in reversed(_log_lines(state)):
        match = MODELS_LOG_RE.match(line)
        if match is not None:
            if match.group(2) is None:
                break
            return {"top": match.group(2), "builder": match.group(3), "source": "roadmap"}
    try:
        return machine_models()
    except RoadmapError:  # a bad setting is `models show`'s to report; the status payload still reads
        return {"top": None, "builder": None, "source": "machine"}


def roadmap_tiers(state: State | None) -> dict[str, str] | None:
    """The roadmap's own two tiers ({top, builder}) when its Log holds a `models:` choice; None when the
    roadmap follows the machine (or there is no state)."""
    if state is None:
        return None
    found = roadmap_models(state)
    if found["source"] != "roadmap":
        return None
    return {"top": found["top"], "builder": found["builder"]}


def _checked_tiers(value: Any, what: str) -> dict[str, str]:
    """`{"top": <tier>, "builder": <tier>}` with each tier one the user may choose, or RoadmapError."""
    if not isinstance(value, dict) or set(value) != {"top", "builder"}:
        raise RoadmapError(f'{what} must be {{"top": <tier>, "builder": <tier>}}')
    return {group: settings.check_tier(group, str(value[group])) for group in ("top", "builder")}


def models_set(state: State, top: str | None, builder: str | None) -> dict[str, Any]:
    """`models set --top <tier> --builder <tier>`: the roadmap's own tiers, as one Log line."""
    if top is None or builder is None:
        raise RoadmapError("models set needs --top <tier> and --builder <tier>. Fix: give both")
    tiers = _checked_tiers({"top": top, "builder": builder}, "models set")
    append_log(state, f"models: top={tiers['top']} builder={tiers['builder']}")
    return {"slug": state.slug, **roadmap_models(state)}


def models_machine(state: State) -> dict[str, Any]:
    """`models machine`: the roadmap follows the machine's settings again, as one Log line."""
    append_log(state, "models: machine")
    return {"slug": state.slug, **roadmap_models(state)}


def _models_state(cwd: Path, slug: str | None) -> State | None:
    """The state `models show` reads the roadmap's tiers from, found the way every command finds it: by
    `slug`, else through the repository's roadmap marker, from any checkout of the owning repository, and
    always the copy in the roadmap's home (a slice worktree's copy of the file lags). None: outside a
    repository, or no open roadmap here, so the machine's settings apply. Several open roadmaps and no
    `slug`: RoadmapError that asks for it."""
    try:
        root = _root(cwd)
    except RoadmapError:
        if slug:
            raise
        return None
    if slug:
        try:
            state = load_state(root, slug)
        except RoadmapError:  # a checkout cut before the file was committed: the marker or the registry names its home
            marker = marker_read(root)
            homes = [marker["home"]] if marker is not None and marker["slug"] == slug else []
            repo = _main_repo_name(root)
            homes += [str(entry["home"]) for entry in registry_list()
                      if entry.get("repo") == repo and entry.get("slug") == slug]
            for home_path in homes:
                if (Path(home_path) / STATE_DIR / f"{slug}.md").is_file():
                    return load_state(Path(home_path), slug)
            raise
        home = Path(state.header["home"])
        if home.is_dir() and state.path is not None and not gs._same_path(state.path.parent.parent.parent, home):
            try:
                return load_state(home, slug)
            except (RoadmapError, OSError, ValueError):
                pass
        return state
    try:
        found = locate_roadmap(cwd)
    except RoadmapError as exc:
        if str(exc) == NO_ROADMAP:
            return None
        raise
    if found["status"] == "released" or not found["home_ok"]:
        return None
    home = Path(found["home"])
    still_open = [item["slug"] for item in local_roadmaps(home) if item["mine"] and item["open"]]
    if len(still_open) > 1:
        raise RoadmapError(f"several roadmaps are open ({', '.join(still_open)}); pass --slug <slug>")
    try:
        return load_state(home, found["slug"])
    except (RoadmapError, OSError, ValueError):
        return None


def models_show_for(
    cwd: Path, slug: str | None, machine: bool = False, top: str | None = None, builder: str | None = None,
) -> dict[str, Any]:
    """`models show`: the model every role starts on, and `source` (`roadmap`: this roadmap's own tiers, or
    a choice not yet stored; `machine`: the settings of `/roadmap:install`). `--machine` gives the machine's
    whatever the folder; `--top` and `--builder` together show what a choice would give, storing nothing."""
    if (top is None) != (builder is None):
        raise RoadmapError("models show: --top and --builder go together. Fix: give both")
    if machine and top is not None:
        raise RoadmapError("models show: --machine and --top/--builder exclude each other. Fix: give one")
    if top is not None:
        return {**settings.models_show(_checked_tiers({"top": top, "builder": builder}, "models show")),
                "source": "roadmap"}
    if not machine:
        tiers = roadmap_tiers(_models_state(cwd, slug))
        if tiers is not None:
            return {**settings.models_show(tiers), "source": "roadmap"}
    return {**settings.models_show(), "source": "machine"}


def look_at_links(state: State) -> dict[str, str]:
    """Each gate's link from its last `look-at <gate-id>: <value>` line: a path, a URL or `none`."""
    links: dict[str, str] = {}
    for line in _log_lines(state):
        match = LOOK_AT_LOG_RE.match(line)
        if match is not None:
            links[match.group(2)] = match.group(3)
    return links


LOOK_AT_ASK = "ask in the run's session."
LOOK_AT_NO_FILE = "the slice named no file; " + LOOK_AT_ASK
# words first: a text that starts with the path is a path to the board (`lookKind`); an intake link is one too
LOOK_AT_MISSING = "the link names {path}, which is not there yet; " + LOOK_AT_ASK
LOOK_AT_URL_RE = re.compile(r"https?://\S+")
LOOK_AT_GATE_RE = re.compile(r"([a-z0-9][a-z0-9-]*)\s+(\S.*)")
# a path the lead names is relative to its worktree: never absolute, never out of it
LOOK_AT_ABSOLUTE_RE = re.compile(r"^(?:[A-Za-z]:|[/\\~])")


def look_at_gates(state: State, slice_id: str) -> list[dict[str, str]]:
    """The open gates the user owns whose `ready-when` names this slice's merge, except a gate that
    only waits for a key in `.env` (its auto-tick owns it). A release gate that waits for the slice is
    one: the user looks at the result."""
    found: list[dict[str, str]] = []
    for gate in state.gates:
        if gate["ticked"] == "yes" or gate["owner"] != "user" or ENV_GATE_RE.match(gate["done-when"]):
            continue
        kind, ids = parse_ready_when(gate.get("ready-when", ""))
        if kind == "merged" and slice_id in ids:
            found.append(gate)
    return found


def look_at_home(state: State, gate: dict[str, str], default: str) -> str:
    """The folder a gate's relative link resolves against: the home of the other repository when every
    slice whose merge makes the gate ready works there (its file merged into that repository), else
    `default` (the owning roadmap's home)."""
    try:
        kind, ids = parse_ready_when(gate.get("ready-when", ""))
    except RoadmapError:
        return default
    repos: set[str] = set()
    for sid in ids if kind == "merged" else []:
        row = next((r for r in state.slices if r["id"] == sid), None)
        repos.add(slice_repo(row) if row is not None else "")
    if len(repos) != 1 or "" in repos:
        return default
    repo = next((r for r in state.repos if r["name"] == next(iter(repos))), None)
    return repo["home"] if repo is not None and repo["home"] else default


def look_at_found(path: str) -> bool:
    """Whether an absolute look-at path names a file or folder that is there, by `_you_find`'s rule
    (`out/0003` finds `out/0003_orders.sql`). True when the path cannot be checked (`~`, an error)."""
    if not path or path.startswith("~"):
        return True
    target = Path(path)
    try:
        return not target.name or _you_find(target.parent, target.name) is not None
    except (OSError, ValueError):
        return True


def look_at_text(gate: dict[str, str], link: str, readiness: str, home: str) -> str:
    """What the user is told to open for one gate: the link as an absolute path under `home` (a URL
    stays as it is), or, for a gate whose slice merged without naming one, a sentence saying so.
    A path that is not there while the gate is ready and not ticked is named in LOOK_AT_MISSING.
    Empty when there is nothing to say: a link of `none`, a gate that is not ready, a gate no slice
    makes ready."""
    if link and link != LOOK_AT_NONE:
        if LOOK_AT_URL_RE.fullmatch(link):
            return link
        if LOOK_AT_ABSOLUTE_RE.match(link):
            path = link
        else:
            rel = link[2:] if link.startswith("./") else link
            path = f"{home.rstrip('/')}/{rel}"
        checked = bool(home) or path == link  # a relative link under no home cannot be checked
        if readiness == "ready" and gate["ticked"] != "yes" and checked and not look_at_found(path):
            return LOOK_AT_MISSING.format(path=path)
        return path
    if link or readiness != "ready" or gate["ticked"] == "yes":
        return ""
    kind, _ = parse_ready_when(gate.get("ready-when", ""))
    if kind != "merged" or ENV_GATE_RE.match(gate["done-when"]):
        return ""
    return LOOK_AT_NO_FILE


def _report_block(text: str, heading: str) -> list[str]:
    """The lines of the last `heading` block of a report, up to the next `## ` heading."""
    lines = text.splitlines()
    starts = [i for i, line in enumerate(lines) if line.strip() == heading]
    if not starts:
        raise RoadmapError(f"no '{heading}' block in the reply")
    block: list[str] = []
    for line in lines[starts[-1] + 1 :]:
        if line.strip().startswith("## "):
            break
        block.append(line.strip())
    return block


def report_look_at(block: list[str]) -> tuple[list[dict[str, str]], list[str]]:
    """Every `- look-at: <gate id> <value>` line of a report block, in order, as {gate, value};
    and the look-at lines that do not read so (no gate id, or no value)."""
    entries: list[dict[str, str]] = []
    bad: list[str] = []
    for line in block:
        if not line.startswith("- "):
            continue
        key, sep, rest = line[2:].partition(":")
        if not sep or key.strip() != "look-at":
            continue
        match = LOOK_AT_GATE_RE.fullmatch(rest.strip())
        if match is None:
            bad.append(line)
        else:
            entries.append({"gate": match.group(1), "value": match.group(2).strip()})
    return entries, bad


def look_at_value_ok(value: str) -> bool:
    """A look-at value a lead may name: `none`, an http(s) URL, or a path inside its worktree
    (never absolute, never with a `..` part)."""
    if value == LOOK_AT_NONE or LOOK_AT_URL_RE.fullmatch(value):
        return True
    return not (LOOK_AT_ABSOLUTE_RE.match(value) or ".." in Path(value).parts)


def look_at_check(report_text: str, gate_ids: list[str], worktree: Path) -> dict[str, Any]:
    """The lead's check of its own report file, read-only and from the worktree: every gate id given
    has a `look-at` line, no line names another gate, and a path exists in the worktree (a URL is
    http or https; `none` is allowed). Refused with every finding, one phrase each."""
    entries, bad = report_look_at(_report_block(report_text, REPORT_SPECS["lead"][0]))
    problems = [f"a look-at line needs a gate id and a value: {line!r}" for line in bad]
    named = {entry["gate"] for entry in entries}
    problems += [f"gate {gid} has no look-at line" for gid in gate_ids if gid not in named]
    problems += [f"look-at names gate {gid}, which is not in the command" for gid in dict.fromkeys(
        entry["gate"] for entry in entries) if gid not in gate_ids]
    for entry in entries:
        value = entry["value"]
        if value == LOOK_AT_NONE or LOOK_AT_URL_RE.fullmatch(value):
            continue
        if not look_at_value_ok(value):
            problems.append(f"gate {entry['gate']}: {value!r} is not a path inside the worktree; give it relative to the worktree")
        elif not (worktree / value).exists():
            problems.append(f"gate {entry['gate']}: path {value!r} does not exist in the worktree")
    if problems:
        raise RoadmapError("look-at check failed: " + "; ".join(problems))
    return {"ok": True, "gates": list(gate_ids), "links": {entry["gate"]: entry["value"] for entry in entries}}


def look_at_kickoff(state: State, slice_id: str, check_cmd: str, report_path: str) -> str:
    """The lead kickoff's text on the gates this slice's merge makes ready: each one's id, title and
    done-when, the report line to write for it, and the check to run on the report file
    (`report_path`) before ending. Empty when no gate is meant."""
    gates = look_at_gates(state, slice_id)
    if not gates:
        return ""
    lines = ["Gates your merge makes ready: the user opens the thing each one names."]
    for gate in gates:
        lines.append(f"  - `{gate['id']}`: {gate['title']} (done when: {gate['done-when'] or 'no check given'})")
    lines += [
        "  Write one line per gate into the report, in the form `- look-at: <gate id> <where>`. Name the file,",
        "  folder or page the user opens to do that gate: a path relative to your worktree that exists there, a",
        "  URL starting with http:// or https://, or `none` when there is nothing to open.",
    ]
    ids = " ".join(gate["id"] for gate in gates)
    lines += [
        f"  Before you end, write the report block to `{report_path}` (step 5), run",
        f"  `{check_cmd} \"{report_path}\" {ids}` from your worktree, and fix the report in that file until it passes.",
        "  If the Write tool refuses that file, run no check: put the `look-at` lines in the block you reply with.",
    ]
    return "\n".join(lines)


def _triage_links(triage: dict[str, Any]) -> dict[str, str]:
    """Each triage gate's optional `look_at`, checked: a link known at intake, a page that exists."""
    links: dict[str, str] = {}
    for item in triage.get("gates", []):
        if item.get("look_at"):
            links[validate_id(item["id"])] = check_free_value(str(item["look_at"]), f"gate {item['id']} look_at")
    return links


def _log_links(state: State, links: dict[str, str]) -> None:
    for gate_id, value in links.items():
        append_log(state, f"look-at {gate_id}: {value}")


def _blank_slice(**values: str) -> dict[str, str]:
    row = {col: "" for col in SLICE_COLUMNS}
    row.update({"lane": "repo", "wave": "1", "contract": "", "codex": "", "lead": "agent", "relaunches": "0"})
    row.update(values)
    return row


def _blank_gate(**values: str) -> dict[str, str]:
    row = {col: "" for col in GATE_COLUMNS}
    row.update({"lane": "manual", "owner": "user", "kind": "advisory", "ticked": "no"})
    row.update(values)
    return row


def init_state(
    slug: str, home: Path, triage: dict[str, Any], status: str = "setup", root: Path | None = None,
) -> State:
    validate_id(slug)
    if status not in ("setup", "intake"):
        raise RoadmapError(f"init status {status!r}: setup or intake")
    header = dict(HEADER_DEFAULTS)
    header["status"] = status
    header["home"] = Path(home).resolve().as_posix()
    header["owner"] = f"{installation_id()} {owner_label(root or Path(home))}"
    if "concurrency" in triage:
        header["concurrency"] = str(int(triage["concurrency"]))
    slices, gates = _triage_rows(triage)
    _check_cut(slices, gates)
    links = _triage_links(triage)
    state = State(
        slug=slug, header=header, slices=slices, gates=gates, sections={name: "" for name in SECTIONS},
        context=triage_context(triage.get("slices", [])),
    )
    derive_waves(state)
    append_log(state, f"{status}: {len(slices)} slices, {len(gates)} gates")
    _log_links(state, links)
    if "models" in triage:  # intake's answer to "keep this machine's defaults?"; nothing is stored on a yes
        tiers = _checked_tiers(triage["models"], "init: models")
        append_log(state, f"models: top={tiers['top']} builder={tiers['builder']}")
    return state


GATE_TITLE_MAX = 60  # a new gate's title names the task only; a file that already holds a longer one still loads


def check_gate_title(gate: dict[str, str]) -> None:
    """A new gate's title holds at most `GATE_TITLE_MAX` characters: its date, time window or condition is a
    step of its own. Checked where a gate is written new (`init`, `slices add`, `tune add`), never at load."""
    if len(gate["title"]) > GATE_TITLE_MAX:
        raise RoadmapError(
            f"gate {gate['id']} title has {len(gate['title'])} characters, over {GATE_TITLE_MAX}: a title names"
            " the task only; put its date, time window or condition in kickoff as the first step, `When: ...`"
        )


def _triage_rows(triage: dict[str, Any]) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """The slice and gate rows a triage JSON describes, each cell checked; a gate's title is held to
    `GATE_TITLE_MAX` and its optional `kickoff` (steps separated by ';') is kept."""
    slices = [
        _blank_slice(
            id=validate_id(item["id"]), title=item["title"], lane=item.get("lane", "repo"),
            size=item.get("size", ""), lead=item.get("lead", "agent"),
            description=" ".join(str(item.get("description") or "").split()),
            **{"depends-on": ", ".join(item.get("depends_on", [])), "plan-after": item.get("plan_after", "")},
        )
        for item in triage.get("slices", [])
    ]
    gates = [
        _blank_gate(
            id=validate_id(item["id"]), title=item["title"], lane=item.get("lane", "manual"),
            owner=item.get("owner", "user"), kind=item.get("kind", "advisory"),
            blocks=", ".join(item.get("blocks", [])),
            kickoff=str(item.get("kickoff") or ""),
            **{"done-when": item.get("done_when", ""), "ready-when": str(item.get("ready_when") or "")},
        )
        for item in triage.get("gates", [])
    ]
    for kind, rows in (("slice", slices), ("gate", gates)):
        for item in rows:
            for key, value in item.items():
                item[key] = check_enum(kind, key, check_value(kind, key, value))
    for gate in gates:
        check_gate_title(gate)
    return slices, gates


def _check_cut(slices: list[dict[str, str]], gates: list[dict[str, str]]) -> None:
    """Lanes, dependencies and gate kinds of a whole cut: every name it uses is one of its slices."""
    ids = {row["id"] for row in slices}
    for row in slices:
        try:
            check_lane(row["lane"])
        except RoadmapError as exc:
            raise RoadmapError(f"slice {row['id']}: {exc}") from None
        for dep in (*split_list(row["depends-on"]), *split_list(row["plan-after"])):
            if dep not in ids:
                raise RoadmapError(f"slice {row['id']} depends on unknown slice {dep!r}")
    refuse_parked_deps(slices)
    _check_gates(gates, ids)


def _check_gates(gates: list[dict[str, str]], ids: set[str]) -> None:
    """Every slice a gate blocks or waits for is one of `ids`; the kind fits what it holds."""
    for row in gates:
        for dep in split_list(row["blocks"]):
            if dep not in ids:
                raise RoadmapError(f"gate {row['id']} blocks unknown slice {dep!r}")
        check_ready_when(row, ids)
        check_gate_kind(row)


def slices_add(state: State, triage: dict[str, Any]) -> dict[str, Any]:
    """Grow the cut during intake: the triage's slices and gates are built exactly as `init`
    builds them and appended, their Context blocks written, the waves derived again. Every item
    is checked before any is written."""
    status = state.header["status"]
    if status != "intake":
        raise RoadmapError(f"status is {status}: slices add runs at intake; later work is a tune round or a new intake")
    slices, gates = _triage_rows(triage)
    if not slices and not gates:
        raise RoadmapError("slices add: no slices or gates given")
    taken = {row["id"] for row in (*state.slices, *state.gates)}
    for row in (*slices, *gates):
        if row["id"] in taken:
            raise RoadmapError(f"slices add: id {row['id']!r} is already taken")
        taken.add(row["id"])
    _check_cut([*state.slices, *slices], [*state.gates, *gates])
    links = _triage_links(triage)
    context = triage_context(triage.get("slices", []))
    state.slices.extend(slices)
    state.gates.extend(gates)
    state.context.update(context)
    derive_waves(state)
    added = [row["id"] for row in slices]
    gate_ids = [row["id"] for row in gates]
    append_log(state, f"slices added: {', '.join(added + gate_ids)}")
    _log_links(state, links)
    return {"added": added, "gates": gate_ids}


def triage_context(items: list[dict[str, Any]]) -> dict[str, str]:
    """Each triage slice item's `context` (its Settled and Out lines) plus its open-questions
    block. An item without `context` gets the open-questions list alone when it has questions,
    and no block otherwise."""
    context: dict[str, str] = {}
    for item in items:
        text = (item.get("context") or "").strip()
        questions = [str(q).strip() for q in item.get("open_questions") or [] if str(q).strip()]
        if not text and not questions:
            continue
        if text and not any(line.startswith("Settled:") for line in text.splitlines()):
            raise RoadmapError(f"slice {item['id']}: context needs a line starting 'Settled:'")
        if questions:
            block = ["Open questions:", *(f"  {n}. {q}" for n, q in enumerate(questions, start=1))]
        else:
            block = ["Open questions: none. I have everything."]
        body = "\n".join([text, *block] if text else block)
        try:
            context[item["id"]] = check_context(body)
        except RoadmapError as exc:
            raise RoadmapError(f"slice {item['id']}: {exc}") from None
    return context


TUNE_ID_RE = re.compile(r"^t\d+-")
TUNE_SIZES: tuple[str, ...] = ("S", "M")


def tune_add(
    state: State, items: list[dict[str, Any]], statuses: dict[str, str] | None = None,
    gates: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Add one tune round's slices: each tweaks one merged slice (`tunes`), builds in its lane,
    depends on it, and lands one wave past the header's. The first call at `merged` opens the
    round (`tune-round` + 1, status `tuning`); later calls in the round add to it. `gates` are
    built as `slices add` builds them (`ready_when` included) and may name the new slices. Every
    item is checked before any is written. `statuses` are the slices' derived statuses (read
    from git through home when omitted)."""
    status = state.header["status"]
    if status not in ("merged", "tuning"):
        raise RoadmapError(f"status is {status}: tune add runs at merged or tuning")
    if not items:
        raise RoadmapError("tune add: no slices given")
    if statuses is None:
        payload = gather_status(Path(state.header["home"]), state.slug, None, use_gh=False)
        statuses = {item["id"]: item["status"] for item in payload["slices"]}
    taken = {row["id"] for row in (*state.slices, *state.gates)}
    wave = int(state.header["wave"] or "1") + 1
    rows: list[dict[str, str]] = []
    for item in items:
        ident = validate_id(str(item.get("id", "")))
        if not TUNE_ID_RE.match(ident):
            raise RoadmapError(f"tune slice {ident!r}: ids read t<round>-<name>, like t1-card-colors")
        if ident in taken:
            raise RoadmapError(f"tune slice {ident!r}: that id is taken")
        taken.add(ident)
        size = str(item.get("size", ""))
        if size not in TUNE_SIZES:
            raise RoadmapError(
                f"tune slice {ident}: size {size!r}; a tune slice is S or M, an L change is new work"
                " (close with /roadmap:done, then /roadmap:intake)"
            )
        parent_id = str(item.get("tunes", ""))
        parent = next((row for row in state.slices if row["id"] == parent_id), None)
        if parent is None:
            raise RoadmapError(f"tune slice {ident}: tunes {parent_id!r} is no slice of this roadmap")
        if statuses.get(parent_id) != "merged":
            raise RoadmapError(
                f"tune slice {ident}: {parent_id} is not merged ({statuses.get(parent_id, 'unknown')});"
                " a tune slice changes what a merged slice built"
            )
        title = str(item.get("title") or "").strip()
        if not title:
            raise RoadmapError(f"tune slice {ident}: no title")
        row = _blank_slice(
            id=ident, title=title, lane=parent["lane"], wave=str(wave), size=size, tunes=parent_id,
            description=" ".join(str(item.get("description") or "").split()),
            **{"depends-on": parent_id},
        )
        if str(item.get("lead", "agent")) != "agent":  # headless is for a slice too big for one session
            raise RoadmapError(f"tune slice {ident}: lead {item['lead']!r}; a tune slice is S or M and its lead is agent")
        for key, value in row.items():
            check_enum("slice", key, check_value("slice", key, value))
        rows.append(row)
    gate_rows = _triage_rows({"gates": gates or []})[1]
    links = _triage_links({"gates": gates or []})
    for gate in gate_rows:
        if gate["id"] in taken:
            raise RoadmapError(f"tune gate {gate['id']!r}: that id is taken")
        taken.add(gate["id"])
    _check_gates(gate_rows, {row["id"] for row in (*state.slices, *rows)})
    context = triage_context(items)
    if status == "merged":
        state.header["tune-round"] = str(int(state.header["tune-round"] or "0") + 1)
        set_status(state, "tuning")
        append_log(state, f"tune round {state.header['tune-round']}")
    state.slices.extend(rows)
    state.gates.extend(gate_rows)
    state.context.update(context)
    added = [row["id"] for row in rows]
    gate_ids = [gate["id"] for gate in gate_rows]
    append_log(state, f"tune add: {', '.join(added + gate_ids)} (wave {wave})")
    _log_links(state, links)
    result: dict[str, Any] = {"added": added, "round": int(state.header["tune-round"]), "wave": wave}
    if gate_ids:
        result["gates"] = gate_ids
    return result


def derive_waves(state: State) -> dict[str, int]:
    """Wave 1 for a slice with no plan-after, else one past its latest plan-after slice. The
    header wave goes back to 1. A plan-after cycle is refused."""
    after = {row["id"]: split_list(row["plan-after"]) for row in state.slices}
    waves: dict[str, int] = {}
    for sid in topo_order(after):
        waves[sid] = max((waves[dep] for dep in after[sid] if dep in waves), default=0) + 1
    for row in state.slices:
        row["wave"] = str(waves[row["id"]])
    state.header["wave"] = "1"
    return {row["id"]: waves[row["id"]] for row in state.slices}


def apply_set(state: State, kind: str, ident: str, pairs: list[str]) -> None:
    if kind == "header":
        target, allowed = state.header, HEADER_KEYS
    elif kind == "slice":
        target, allowed = slice_row(state, ident), SLICE_COLUMNS
    elif kind == "gate":
        target, allowed = gate_row(state, ident), GATE_COLUMNS
    elif kind == "repo":
        target, allowed = repo_row(state, ident), REPO_COLUMNS
    else:
        raise RoadmapError(f"set what? slice, gate, repo or header, not {kind!r}")
    # every pair is checked before any is written: a refusal leaves the row as it was
    updates: dict[str, str] = {}
    for pair in pairs:
        key, sep, value = pair.partition("=")
        if not sep or key not in allowed:
            raise RoadmapError(f"unknown key {key!r} for {kind}; allowed: {', '.join(allowed)}")
        if key == "id":
            raise RoadmapError("ids are fixed at init")
        if kind == "repo" and key == "name":
            raise RoadmapError("repo names are fixed at repos add")
        if kind == "header" and key == "status" and value not in STATUSES:
            raise RoadmapError(f"status {value!r} not in {STATUSES}")
        if kind == "header" and key == "stale-after":
            parse_duration(value)
        # refused when written; a file that already holds one still loads (`board_header` reads it as no board)
        if kind == "header" and key == "board-url" and value.strip() and not board_url_ok(value.strip()):
            raise RoadmapError(f"header board-url={value!r}: http on 127.0.0.1, localhost or ::1, no user part, or empty")
        if kind == "header" and key == "board-pid" and value.strip() and not board_pid_ok(value.strip()):
            raise RoadmapError(f"header board-pid={value!r}: a pid above 1, or empty")
        if kind == "slice" and key in ("branch", "base-sha") and value.strip():
            slice_git_cell({**target, key: value.strip()}, key)  # both reach git as arguments
        updates[key] = check_enum(kind, key, check_value(kind, key, value.strip()))
    if kind == "gate":
        check_gate_kind({**target, **updates})
        check_ready_when({**target, **updates}, {row["id"] for row in state.slices})
    if kind == "header" and "status" in updates:
        set_status(state, updates.pop("status"))
    target.update(updates)
    if kind == "header" and "setup-checks" in updates:
        # the tail runs the Success criteria copy: a check command fixed mid-wave reaches it now.
        # Only the first `- checks:` line is the project's (the manifest writes it first); a
        # slice whose id is `checks` has its own verify line under it, kept as it is.
        criteria = state.sections.get("Success criteria", "").splitlines()
        first = next((n for n, line in enumerate(criteria) if line.startswith("- checks:")), None)
        if first is not None:
            criteria[first] = checks_line(state)
        state.sections["Success criteria"] = "\n".join(criteria)


def checks_line(state: State) -> str:
    """The Success criteria line of the project checks, from the header's `setup-checks`."""
    return f"- checks: {state.header['setup-checks'] or '(none detected)'}"


# --------------------------------------------------------------------------
# handoff block
# --------------------------------------------------------------------------

HANDOFF_HEADING = "## Roadmap handoff"
HANDOFF_KEYS: tuple[str, ...] = (
    "id", "depends-on", "files-owned", "gates", "out-of-scope", "provides", "size", "verify", "lead",
)
# optional keys and their defaults: a plan may leave them out
# `repo`: the repository the slice's files live in, `.` for this one (an other-repo slice names
# its Repos row; plan-check and the manifest refuse a mismatch with the lane)
HANDOFF_OPTIONAL: dict[str, str] = {"external": "none", "repo": "."}


def parse_handoff(text: str, source: str = "<plan>") -> dict[str, Any]:
    lines = text.splitlines()
    try:
        start = next(i for i, line in enumerate(lines) if line.strip() == HANDOFF_HEADING)
    except StopIteration:
        raise RoadmapError(f"{source}: no '{HANDOFF_HEADING}' section") from None
    raw: dict[str, str] = {}
    for line in lines[start + 1 :]:
        if line.startswith("## "):
            break
        if not line.startswith("- "):
            continue
        key, sep, value = line[2:].partition(":")
        if sep and (key.strip() in HANDOFF_KEYS or key.strip() in HANDOFF_OPTIONAL):
            raw[key.strip()] = value.strip()
    missing = [key for key in HANDOFF_KEYS if key not in raw]
    if missing:
        hint = " — add `- provides: <exports or none>` after out-of-scope" if missing == ["provides"] else ""
        raise RoadmapError(f"{source}: handoff block missing {missing}{hint}")
    if raw["size"] not in SIZES:
        raise RoadmapError(f"{source}: size {raw['size']!r} not in {SIZES}")
    if raw["lead"] not in LEAD_TYPES:
        raise RoadmapError(f"{source}: lead {raw['lead']!r} not in {LEAD_TYPES}")
    return {
        "id": validate_id(raw["id"]),
        "depends_on": split_list(raw["depends-on"]),
        "files_owned": split_list(raw["files-owned"]),
        "gates": split_list(raw["gates"]),
        "out_of_scope": raw["out-of-scope"],
        "provides": raw["provides"],
        "size": raw["size"],
        "verify": raw["verify"].strip("`").strip(),
        "lead": raw["lead"],
        **{key.replace("-", "_"): raw.get(key) or default for key, default in HANDOFF_OPTIONAL.items()},
    }


def load_handoffs(state: State, root: Path) -> dict[str, dict[str, Any]]:
    handoffs: dict[str, dict[str, Any]] = {}
    for row in state.slices:
        if not row["plan"]:
            continue
        path = root / row["plan"]
        if not path.is_file():
            raise RoadmapError(f"slice {row['id']}: plan {row['plan']} not found under {root}")
        block = parse_handoff(path.read_text(encoding="utf-8"), row["plan"])
        if block["id"] != row["id"]:
            raise RoadmapError(
                f"slice {row['id']}: plan {row['plan']} carries handoff id {block['id']!r}"
            )
        if block["repo"] != (slice_repo(row) or "."):
            raise RoadmapError(
                f"slice {row['id']}: plan {row['plan']} carries handoff repo {block['repo']!r}, lane {row['lane']!r}"
            )
        handoffs[row["id"]] = block
    return handoffs


def find_slice_doc(root: Path, folder: str, slice_id: str, suffix: str) -> Path | None:
    """`<folder>/<YYYY-MM-DD>-<id><suffix>.md`, the last by name (the newest date). The id is
    matched whole: slice `api` never picks `x-api`'s file."""
    directory = root / folder
    if not directory.is_dir():
        return None
    pattern = re.compile(rf"^\d{{4}}-\d{{2}}-\d{{2}}-{re.escape(slice_id)}{re.escape(suffix)}\.md$")
    hits = sorted(p for p in directory.iterdir() if p.is_file() and pattern.match(p.name))
    return hits[-1] if hits else None


CODEX_REVIEW_HEADING = "## Codex review"
CODEX_PENDING = "(pending)"


def section_body(text: str, heading: str) -> str:
    """The lines under a `## ` heading up to the next `#`/`## ` heading; "" when it is absent."""
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.strip() == heading), None)
    if start is None:
        return ""
    body: list[str] = []
    for line in lines[start + 1:]:
        if line.startswith(("# ", "## ")):
            break
        body.append(line)
    return "\n".join(body)


def plan_check(state: State, root: Path, slice_id: str) -> dict[str, Any]:
    """Did the planner leave a spec and a plan whose handoff block parses and names this slice?
    Read-only; `ok` only with no problems."""
    row = slice_row(state, slice_id)
    plan = find_slice_doc(root, "docs/plans", slice_id, "")
    spec = find_slice_doc(root, "docs/specs", slice_id, "-design")
    problems: list[str] = []
    if plan is None:
        problems.append(f"no plan docs/plans/<date>-{slice_id}.md")
    if spec is None:
        problems.append(f"no spec docs/specs/<date>-{slice_id}-design.md")
    block: dict[str, Any] = {}
    if plan is not None:
        rel = plan.relative_to(root).as_posix()
        text = plan.read_text(encoding="utf-8-sig")
        try:
            block = parse_handoff(text, rel)
        except RoadmapError as exc:
            problems.append(str(exc))
        else:
            if block["id"] != slice_id:
                problems.append(f"handoff id {block['id']} != {slice_id}")
            expected = slice_repo(row) or "."
            if block["repo"] != expected:
                problems.append(f"handoff repo {block['repo']} != {expected}")
            lead = row["lead"] or "agent"
            if block["lead"] != lead:
                problems.append(
                    f"handoff lead {block['lead']} != {lead}: the slice's row holds the user's answer and decides;"
                    f" write `- lead: {lead}` in the plan"
                )
        if section_body(text, CODEX_REVIEW_HEADING).strip() == CODEX_PENDING:
            problems.append("codex review pending")
    return {
        "ok": not problems,
        "plan": plan.relative_to(root).as_posix() if plan else None,
        "spec": spec.relative_to(root).as_posix() if spec else None,
        "size": block.get("size"), "lead": block.get("lead"), "provides": block.get("provides"),
        "files_owned": block.get("files_owned", []), "external": block.get("external"),
        "problems": problems,
    }


# --------------------------------------------------------------------------
# status derivation
# --------------------------------------------------------------------------

# `discussing` and `settled` are intake's only: a work slice with open questions, or without
SLICE_STATUSES: tuple[str, ...] = (
    "parked", "triaged", "planned", "queued", "building", "pr-open", "merged", "blocked", "paused", "discussing",
    "settled",
)
# None: the worktree_root setting (settings.py); a test may set a folder here
WORKTREES_DIR: Path | None = None


def worktrees_dir() -> Path:
    """Where slice, home and integration worktrees live: the worktree_root setting."""
    return WORKTREES_DIR if WORKTREES_DIR is not None else Path(settings.load_settings()["worktree_root"])


def main_checkout(home: Path) -> Path:
    """The main repo's checkout: a worktree home resolves to the checkout that owns it."""
    common = gs._git_out(["rev-parse", "--git-common-dir"], home)
    if common:
        path = Path(common)
        if not path.is_absolute():
            path = home / path
        return path.resolve().parent
    return home.resolve()


def _main_repo_name(home: Path) -> str:
    """Folder name of the main repo: a worktree home shares its data and worktree names."""
    return main_checkout(home).name


def repo_folder_problem(folder: Path) -> str | None:
    """Why `<worktree_root>/<repo>` cannot hold worktrees, or None: it is a git checkout (the
    worktree folder holds the repositories, or the repository's name is an old flat worktree)."""
    if not (folder / ".git").exists():
        return None
    return (
        f"{folder.as_posix()} is a git checkout, so worktrees cannot go inside it. A worktree"
        " folder must not hold your repositories, and a repository must not share its name with an"
        " old worktree folder. Fix: run /roadmap:install and choose another worktree folder, or move"
        " or rename that folder."
    )


def repo_folder(home: Path) -> Path:
    """`<worktree_root>/<repo>`: the folder one repository's new worktrees live in. It is named
    after the main checkout, so a worktree home gives the same folder. Refuses a git checkout."""
    folder = worktrees_dir() / _main_repo_name(home)
    problem = repo_folder_problem(folder)
    if problem is not None:
        raise RoadmapError(problem)
    return folder


def trunk_folder_name(trunk: str) -> str:
    """A trunk's folder name: a `/` in the branch name is written `-`."""
    return trunk.replace("/", "-")


def worktree_path(home: Path, slice_id: str) -> Path:
    return repo_folder(home) / slice_id


def checked_out_worktree(root: Path, branch: str) -> Path | None:
    """Where git has `branch` checked out in a worktree that is not the main checkout, or None.
    The main checkout never counts: a lead must not be sent to build in it."""
    entries = gs.parse_worktrees(gs._git_out(["worktree", "list", "--porcelain"], root) or "")
    main = main_checkout(root)
    for entry in entries:
        path = Path(entry["path"])
        if entry.get("branch") != branch or entry.get("prunable") or gs._same_path(path, main):
            continue
        if path.is_dir():
            return path
    return None


def slice_worktree(row: dict[str, str], run_root: Path, branch: str) -> str:
    """The worktree of a slice, POSIX: its stored cell, else where git has its branch checked out
    (never the main checkout), else the new layout `<worktree_root>/<repo>/<id>`."""
    if row["worktree"]:
        return row["worktree"]
    found = checked_out_worktree(run_root, branch) if run_root.is_dir() else None
    return found.as_posix() if found is not None else worktree_path(run_root, row["id"]).as_posix()


# `busy-until: YYYY-MM-DDTHH:MM`, read tolerantly: a list or checkbox prefix, backticks or bold
# markers around the key, the value or the line, seconds (ignored) and any text after the minute.
# The minute is local time unless exactly `Z` or `+HH:MM` / `-HH:MM` is glued to it (or to its
# seconds); any other zone form (`+0100`, a lowercase `z`) is no hold rather than a misread minute.
BUSY_UNTIL_RE = re.compile(
    r"^(?:(?:[-*+]|\d+[.)])\s+)?(?:\[[ xX]\]\s+)?[`*_]*busy-until[`*_]*\s*:[`*_]*\s*[`*_]*"
    r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2})(?::\d{2}(?:\.\d+)?)?((?-i:Z)|[+-]\d{2}:\d{2})?(?![\d:]|[+-]\d|z|\.\d)",
    re.IGNORECASE,
)
BUSY_UNTIL_CAP_S = 120 * 60  # a busy-until counts for at most this long after the checklist write


def _iso_stamp(value: str) -> float | None:
    """An ISO minute (local time when it names no offset) as epoch seconds; None when malformed
    or when this platform cannot convert it (Windows refuses years before 1970 or past 3000)."""
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except (ValueError, OSError, OverflowError):
        return None


def _minute_stamp(value: str, zone: str = "") -> float | None:
    """`YYYY-MM-DDTHH:MM` in epoch seconds: local time without `zone`, UTC for `Z`, and the
    named offset for `+HH:MM` / `-HH:MM` (no fromisoformat, so every Python reads it alike).
    None when malformed or not convertible."""
    try:
        minute = datetime.strptime(value, "%Y-%m-%dT%H:%M")
        if not zone:
            return minute.timestamp()
        offset = 0
        if zone != "Z":
            match = re.fullmatch(r"([+-])(\d{2}):(\d{2})", zone)
            if match is None or int(match.group(3)) > 59:
                return None
            offset = (int(match.group(2)) * 60 + int(match.group(3))) * (-1 if match.group(1) == "-" else 1)
        return minute.replace(tzinfo=timezone(timedelta(minutes=offset))).timestamp()
    except (ValueError, OSError, OverflowError):
        return None


WORKTREE_PROBES: tuple[tuple[str, ...], ...] = (
    ("ls-files", "-m", "-o", "--exclude-standard", "-z"),  # modified, deleted, untracked
    ("diff", "--cached", "--name-only", "--no-renames", "-z"),  # staged against HEAD (all, before a first commit)
)


def _probe_paths(worktree: Path, args: tuple[str, ...]) -> set[str]:
    """The NUL-separated paths one read-only git listing prints; empty when git fails."""
    try:
        proc = subprocess.run(
            ["git", *args], cwd=str(worktree),
            capture_output=True, timeout=gs.DEFAULT_TIMEOUT, env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
        )
    except (OSError, subprocess.SubprocessError):
        return set()
    if proc.returncode != 0:
        return set()
    return {os.fsdecode(raw) for raw in proc.stdout.split(b"\0") if raw}


def worktree_change_stamps(worktree: Path) -> list[float]:
    """Change times of the files git lists as modified, untracked or staged in `worktree`
    (`git ls-files -m -o --exclude-standard`, so each file inside an untracked folder on its
    own and ignored files never, plus `git diff --cached --name-only`, so an edit, a new file,
    a `git mv` or a `git rm` still counts once staged). A listed path that no longer exists (a
    deletion, the old side of a rename) gives the change time of its nearest existing folder.
    The index file's own time never counts. Read only: no index refresh, no lock
    (`GIT_OPTIONAL_LOCKS=0`); a listing git refuses adds nothing."""
    names: set[str] = set()
    for args in WORKTREE_PROBES:
        names |= _probe_paths(worktree, args)
    stamps: list[float] = []
    top = worktree.resolve()
    for name in names:
        path = worktree / name
        try:
            stamps.append(path.stat().st_mtime)
            continue
        except OSError:
            pass
        folder = path.parent
        while True:
            try:
                if folder.is_dir():
                    stamps.append(folder.stat().st_mtime)
                    break
            except OSError:
                pass
            if folder.resolve() == top or folder.parent == folder:
                break
            folder = folder.parent
    return stamps


def busy_until(checklist: Path) -> float | None:
    """The latest `busy-until: <ISO minute>` line of the lead's checklist, capped at
    BUSY_UNTIL_CAP_S after the checklist's last write: the end of the hold, which
    heartbeat_age counts as a sign of life once it has passed. None without a valid line."""
    try:
        text = checklist.read_text(encoding="utf-8-sig", errors="replace")
        written = checklist.stat().st_mtime
    except OSError:
        return None
    stamps = [
        stamp for stamp in (
            _minute_stamp(match.group(1), match.group(2) or "") for match in (BUSY_UNTIL_RE.match(line.strip()) for line in text.splitlines())
            if match
        ) if stamp is not None
    ]
    return min(max(stamps), written + BUSY_UNTIL_CAP_S) if stamps else None


def heartbeat_age(
    worktree: Path, slice_id: str, now: float | None = None, started: str = ""
) -> int | None:
    """Minutes since the newest of: last commit in the worktree, checklist mtime, the change
    time of every file git lists as modified, untracked or staged (worktree_change_stamps), and the
    row's `started` stamp (ISO minute; a (re)launch resets the clock so a fresh lead gets a
    full stale-after of grace). 0 while the checklist's `busy-until` hold (busy_until) is ahead;
    once the clock reaches it, the hold's end is one more stamp, so a command that overruns it
    gets a full stale-after before the first `stale` line."""
    clock = time.time() if now is None else now
    stamps: list[float] = []
    if started:
        stamp = _iso_stamp(started)
        if stamp is not None:
            stamps.append(stamp)
    if worktree.is_dir():
        checklist = worktree / "tasks" / "roadmap" / f"{slice_id}.md"
        part = checklist_signs(checklist, clock)
        if part is None:
            return 0
        stamps.extend(part)
        stamps.extend(folder_signs(worktree))
    return minutes_since(stamps, clock)


def folder_signs(folder: Path, since: float | None = None) -> list[float]:
    """The folder part of a sign of life: the last commit's time and the change time of every
    modified, untracked or staged path (`worktree_change_stamps`). With `since` (epoch seconds), only
    the stamps at or after it: an agent's signs are the changes made while its attempt runs."""
    stamps: list[float] = []
    if folder.is_dir():
        commit = gs._git_out(["log", "-1", "--format=%ct"], folder)
        if commit and commit.isdigit():
            stamps.append(float(commit))
        stamps.extend(worktree_change_stamps(folder))
    return stamps if since is None else [stamp for stamp in stamps if stamp >= since]


def checklist_signs(checklist: Path, clock: float) -> list[float] | None:
    """The lead's checklist part: its write time and, once a `busy-until` hold has passed, the hold's
    end. None while the hold is ahead of `clock` (the age is then 0). [] without a checklist."""
    if not checklist.is_file():
        return []
    stamps = [checklist.stat().st_mtime]
    until = busy_until(checklist)
    if until is not None:
        if clock < until:
            return None
        stamps.append(until)  # the end of the hold counts as a sign of life
    return stamps


def minutes_since(stamps: list[float], clock: float) -> int | None:
    """Whole minutes from the newest stamp to `clock` (a stamp ahead of the clock, skew, is now);
    None without a stamp."""
    if not stamps:
        return None
    return max(0, int((clock - max(stamps)) // 60))


def heartbeat_buckets(stamps: list[float], now: float, buckets: int = 12, width_s: int = 300) -> list[int]:
    """Events per `width_s` bucket over the last `buckets * width_s` seconds: index 0 is the
    oldest bucket, the last index the newest. A future stamp (clock skew) counts as newest;
    an older one is dropped."""
    counts = [0] * buckets
    for stamp in stamps:
        age = now - stamp
        if age < 0:
            counts[-1] += 1
        elif age < buckets * width_s:
            counts[buckets - 1 - int(age // width_s)] += 1
    return counts


def heartbeat_series(worktree: Path, slice_id: str, base_sha: str, now: float) -> list[int]:
    """The board's sparkline: commits since the cut (`base_sha..HEAD`, plain `HEAD` without a
    cut) plus the checklist's mtime, bucketed. Twelve zeros when the worktree is absent."""
    if not worktree.is_dir():
        return heartbeat_buckets([], now)
    # a `base_sha` that is no commit id is not known: no commit stamps (never a git argument), the checklist still counts
    out = "" if base_sha and not sha_ok(base_sha) else (
        gs._git_out(["log", "--format=%ct", f"{base_sha}..HEAD" if base_sha else "HEAD"], worktree) or ""
    )
    stamps = [float(line) for line in out.splitlines() if line.strip().isdigit()]
    checklist = worktree / "tasks" / "roadmap" / f"{slice_id}.md"
    if checklist.is_file():
        stamps.append(checklist.stat().st_mtime)
    return heartbeat_buckets(stamps, now)


def checklist_progress(worktree: Path, slice_id: str) -> dict[str, int]:
    """Ticked and total task lines of the lead's checklist; zeros when it is absent."""
    path = worktree / "tasks" / "roadmap" / f"{slice_id}.md"
    if not path.is_file():
        return {"done": 0, "total": 0}
    marks = [
        match.group(1) for match in (TODO_RE.match(line) for line in path.read_text(encoding="utf-8", errors="replace").splitlines())
        if match
    ]
    return {"done": sum(1 for mark in marks if mark != " "), "total": len(marks)}


CHECKLIST_HELPER_RE = re.compile(
    r"^- helper ([a-z0-9][a-z0-9-]{0,62}) (started|ended) (\d{4}-\d{2}-\d{2}T\d{2}:\d{2})$"
)


def checklist_helpers(worktree: Path, slice_id: str, started: str = "") -> list[dict[str, str]]:
    """The helpers (an implementer, the reviewer) the lead's checklist shows as running: the lines
    `- helper <name> started <ISO minute>` and `- helper <name> ended <ISO minute>`, in file order. `[{name, since}]`
    for each one started and not ended, by the order of the file (a second `started` for an open name is
    the same helper: the later minute stands; an `ended` for a name that is not open changes nothing). A
    line whose minute is older than the row's `started` is the lead before this one's: ignored, so a dead
    lead's helpers do not linger. A line that does not match exactly is ignored."""
    path = worktree / "tasks" / "roadmap" / f"{slice_id}.md"
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return []
    floor = _minute_stamp(started) if started else None
    open_helpers: dict[str, str] = {}
    for line in text.splitlines():
        found = CHECKLIST_HELPER_RE.match(line.strip())
        if found is None:
            continue
        name, verb, minute = found.groups()
        stamp = _minute_stamp(minute)
        if stamp is None or (floor is not None and stamp < floor):
            continue
        if verb == "started":
            open_helpers.pop(name, None)
            open_helpers[name] = minute
        else:
            open_helpers.pop(name, None)
    return [{"name": name, "since": since} for name, since in open_helpers.items()]


CHECKLIST_MODEL_RE = re.compile(r"^model:\s*(\S+)\s*$")


def checklist_model(worktree: Path, slice_id: str) -> str:
    """The model the lead names on its checklist's first line, `model: <id>`; "" otherwise."""
    path = worktree / "tasks" / "roadmap" / f"{slice_id}.md"
    try:
        with path.open(encoding="utf-8-sig", errors="replace") as handle:
            first = handle.readline()
    except OSError:
        return ""
    match = CHECKLIST_MODEL_RE.match(first.strip())
    return match.group(1) if match else ""


def context_settled(body: str) -> bool:
    """A Context block intake has settled: it holds an `Answers:` line, or no open question."""
    if any(line.startswith("Answers:") for line in body.splitlines()):
        return True
    return not parse_context_block(body)["open_questions"]


MINUTE_FORMAT = "%Y-%m-%dT%H:%M"  # a row's `started` and a pause's retry minute: local time
PAUSE_LIMIT_MIN = 60  # a usage-limit pause, fixed: the limit message's own reset text is never read
PAUSE_SLOT_TEXT = "paused: waiting for a lead slot"
PAUSE_LIMIT_RE = re.compile(r"paused: usage limit, retry after (\d{4}-\d{2}-\d{2}T\d{2}:\d{2})")
PAUSE_KINDS = ("limit", "slot")
RELAUNCH_CAUSES = ("stalled", "limit", "session-end", "slot")
STALLED_RELAUNCHES_MAX = 2  # a third `stalled` relaunch is a stop
THIRD_RELAUNCH_TEXT = "third relaunch due"
PROCESS_REFUSAL_STALE_AFTERS = 3  # a process-guard refusal past this many stale-afters of age is a stop


def limit_back(state: State, now: datetime | None = None) -> dict[str, Any]:
    """`limit back`: this session has just come back from a usage limit. One Log line,
    `limit: session back`; its stamp is the moment, so a fresh session can read it (`limit_back_fact`)."""
    append_log(state, "limit: session back", now)
    return {"log": "limit: session back", "at": state.sections["Log"].splitlines()[-1][2:18]}


def limit_back_fact(state: State, clock: float) -> dict[str, Any] | None:
    """`status`'s `limit_back`: `{at, minutes}` from the Log's last `limit: session back` line (`at`
    its stamp as the Log writes it, `minutes` the whole minutes since) while that is under
    PAUSE_LIMIT_MIN minutes; None past it, and None with no such line (a state of the released version)."""
    for line in reversed(_log_lines(state)):
        match = LIMIT_BACK_LOG_RE.match(line)
        if match is None:
            continue
        try:
            moment = datetime.strptime(match.group(1), "%Y-%m-%d %H:%M").timestamp()
        except (ValueError, OverflowError, OSError):
            return None
        minutes = int(max(0.0, clock - moment) // 60)
        return {"at": match.group(1), "minutes": minutes} if minutes < PAUSE_LIMIT_MIN else None
    return None


def mark(state: State, name: str, value: str | None = None, now: datetime | None = None) -> dict[str, Any]:
    """`mark <name> [--value <text>]`: one Log line `mark <name>: <value>` (`done` without a value), written
    by the step it records so that the step that would repeat it reads it back (`marks_of`). The name is
    one of MARK_NAMES (`memory-w<N>` with N a wave number); the value passes the free-value check and is cut
    at AGENT_REPORT_MAX characters. The caller saves."""
    if not MARK_NAME_RE.match(name):
        raise RoadmapError(f"mark: the name is one of {', '.join(MARK_NAMES)} (N a wave number), not {name!r}; nothing written")
    text = "done" if value is None else neutralise_report_text(check_free_value(value, "mark --value"))
    line = f"mark {name}: {text}"
    append_log(state, line, now)
    return {"name": name, "value": text, "log": line}


def marks_of(state: State) -> dict[str, str]:
    """`status`'s `marks`: the last value per name of the `mark <name>: <value>` lines since the last
    `tune round` line (a tune round's tail writes its own changelog entry and note); {} with none (a
    state of the released version)."""
    found: dict[str, str] = {}
    for line in _log_lines(state):
        if TUNE_ROUND_LOG_RE.match(line):
            found = {}
            continue
        match = MARK_LOG_RE.match(line)
        if match is not None:
            found[match.group(2)] = match.group(3)
    return found


def flaky_of(state: State) -> dict[str, list[str]]:
    """`status`'s `flaky`: per slice, the test ids of its last `flaky <id>: <ids>` line (written by `report`
    from a lead report's `- flaky:` line); a slice whose last line says `none` is left out; {} with none."""
    found: dict[str, list[str]] = {}
    for line in _log_lines(state):
        match = FLAKY_LOG_RE.match(line)
        if match is not None:
            found[match.group(2)] = split_list(match.group(3))
    return {sid: ids for sid, ids in found.items() if ids}


def pause_text(kind: str, now: datetime) -> str:
    """The `blocked` text `relaunch --pause <kind>` writes: a usage-limit pause names the minute
    PAUSE_LIMIT_MIN after `now`, in the form of the row's `started` stamp."""
    if kind == "slot":
        return PAUSE_SLOT_TEXT
    return f"paused: usage limit, retry after {(now + timedelta(minutes=PAUSE_LIMIT_MIN)).strftime(MINUTE_FORMAT)}"


def pause_of(blocked: str) -> dict[str, Any] | None:
    """The one judge of whether a `blocked` text is a pause: `{"cause": "limit", "retry_after":
    <ISO minute>}` or `{"cause": "slot", "retry_after": None}` for exactly the two forms
    `pause_text` writes, None for any other text (a person's block, even one that starts with
    `paused:`, stays an ordinary block)."""
    if blocked == PAUSE_SLOT_TEXT:
        return {"cause": "slot", "retry_after": None}
    match = PAUSE_LIMIT_RE.fullmatch(blocked)
    if match is None:
        return None
    try:
        datetime.strptime(match.group(1), MINUTE_FORMAT)
    except ValueError:
        return None
    return {"cause": "limit", "retry_after": match.group(1)}


def pause_retry_passed(pause: dict[str, Any], now: datetime) -> bool:
    """A slot pause may go at once; a usage-limit pause once its retry minute has come, compared
    as a full date and time (a retry minute on the next day is later than any minute today)."""
    retry = pause.get("retry_after")
    return retry is None or now >= datetime.strptime(retry, MINUTE_FORMAT)


# the two `blocked` texts of a conflict at the branch cut (run §6 step 2), written by `cut` and by
# nothing else; to every reader that knows no cut they are ordinary blocks (never a pause)
CUT_TEXT_MAX = 300  # a question or a recommendation: one line, at most this many characters
CUT_RESOLVING_RE = re.compile(r"cut: resolving ([^\s:]+)")
CUT_QUESTION_RE = re.compile(r"cut conflict: ([^\s:]+): (.+?) Recommended: (.+); owner: user")
CUT_STOP_MAX = 600  # the reason of a stopped cut: `cut-check`'s findings, paths included, cut to this
CUT_STOPPED_RE = re.compile(r"cut stopped: (.+); owner: user")
CUT_NO_REPORT_QUESTION = "The agent that merges {branch} into this slice's branch gave no usable report twice."
CUT_NO_REPORT_RECOMMENDED = "start the agent once more."


def cut_resolving_text(branch: str) -> str:
    """The `blocked` text while a cut agent works on the merge of `branch`."""
    if not branch or re.fullmatch(r"[^\s:]+", branch) is None:
        raise RoadmapError(f"cut: {branch!r} is not a branch name (no space, no colon)")
    return f"cut: resolving {branch}"


def cut_question_text(branch: str, question: str, recommended: str) -> str:
    """The `blocked` text of a cut question that waits for the owner. The question and the
    recommendation are one line each, at most CUT_TEXT_MAX characters; a pair that `cut_of`
    would not read back unchanged is refused."""
    question, recommended = question.strip(), recommended.strip()
    for name, value in (("question", question), ("recommendation", recommended)):
        if not value or value.lower() == "none":
            raise RoadmapError(f"cut: a {name} is needed")
        if "\n" in value or "\r" in value or len(value) > CUT_TEXT_MAX:
            raise RoadmapError(f"cut: the {name} is one line of at most {CUT_TEXT_MAX} characters")
    text = f"cut conflict: {branch}: {question} Recommended: {recommended}; owner: user"
    found = cut_of(text)
    if found is None or (found["branch"], found["question"], found["recommended"]) != (branch, question, recommended):
        raise RoadmapError(
            "cut: the question or the recommendation holds ' Recommended: ' or a branch name with a space or colon;"
            " reword it"
        )
    return text


def cut_of(blocked: str) -> dict[str, str] | None:
    """The one judge of whether a `blocked` text is a cut text: `{"state": "resolving", "branch",
    "question": "", "recommended": ""}` or `{"state": "question", "branch", "question",
    "recommended"}` for exactly the two forms `cut` writes, None for any other text (a person's
    block, even one that starts with `cut:`, stays an ordinary block)."""
    match = CUT_RESOLVING_RE.fullmatch(blocked)
    if match is not None:
        return {"state": "resolving", "branch": match.group(1), "question": "", "recommended": ""}
    match = CUT_QUESTION_RE.fullmatch(blocked)
    if match is None:
        return None
    return {
        "state": "question", "branch": match.group(1), "question": match.group(2), "recommended": match.group(3),
    }


def cut_stopped_text(reason: str) -> str:
    """The `blocked` text of a cut that stopped for a reason no agent can fix, written by
    `cut <id> --stop` from `cut-check`'s findings: one line, an ordinary block to every reader."""
    reason = " ".join(reason.split())
    if not reason:
        raise RoadmapError("cut: a reason is needed")
    if len(reason) > CUT_STOP_MAX:
        reason = reason[:CUT_STOP_MAX - 3].rstrip() + "..."
    return f"cut stopped: {reason}; owner: user"


def cut_stopped_of(blocked: str) -> str | None:
    """The reason of exactly the text `cut_stopped_text` writes, None for any other text. It is no
    cut state to the board (`cut_of` says None): it derives as an ordinary `blocked` row."""
    match = CUT_STOPPED_RE.fullmatch(blocked)
    return match.group(1) if match is not None else None


def cut_text_held(blocked: str) -> bool:
    """`blocked` is one of the cut's own texts (resolving, question or stopped): what `cut --clear`
    empties and `worktrees remove` keeps a worktree for."""
    return cut_of(blocked) is not None or cut_stopped_of(blocked) is not None


def derive_status(row: dict[str, str], facts: dict[str, Any]) -> str:
    if row["lane"] == "parked":
        return "parked"
    if facts.get("intake"):
        return "settled" if facts.get("context_settled") else "discussing"
    if facts.get("merged"):
        return "merged"
    pr = facts.get("pr")
    pr_open = isinstance(pr, dict) and pr.get("state") == "OPEN"
    if row.get("blocked"):
        if pause_of(row["blocked"]) is None:
            return "blocked"
        # a pause is a lead known dead that cannot be replaced yet: not building, not blocked;
        # but an open PR wins over it: that lead finished before it died, so the merge path takes it
        if not pr_open:
            return "paused"
    if pr_open:
        return "pr-open"
    if facts.get("worktree_registered") and row.get("lead-id"):
        return "building"
    if row.get("plan") and facts.get("plan_in_trunk"):
        return "planned" if facts.get("deps_merged") and facts.get("in_wave") else "queued"
    return "triaged"


def derive_flags(
    row: dict[str, str], facts: dict[str, Any], stale_after: int, live_ids: list[str] | None,
    watcher_live: bool | None = None, in_grace: bool = False,
) -> list[str]:
    """`watcher_live` is whether another session's watcher holds a live lease (None: not
    looked at). An orphaned `lead: agent` row with no live lease is also `lead-lost`: an agent
    lead does not outlive the session that started it, and no session watches this roadmap. Not
    while `in_grace` (`lease_grace`): a lead started in the last ten minutes that no lease has
    followed yet."""
    # an other-repo slice whose Repos row or home is missing: its git facts are unknown
    flags: list[str] = ["repo-missing"] if facts.get("repo_missing") else []
    if derive_status(row, facts) != "building":
        return flags
    if facts.get("no_base_sha"):
        flags.append("no-base-sha")
    if not facts.get("worktree_exists"):
        flags.append("gone")
    if live_ids is not None and row.get("lead-id") not in live_ids:
        flags.append("orphaned")
        if watcher_live is False and not in_grace and (row.get("lead") or "agent") == "agent":
            flags.append("lead-lost")
    age = facts.get("age_min")
    if age is not None and age > stale_after:
        flags.append("stale")
    return flags


def pr_merged_into(pr: Any, trunk: str | None) -> bool:
    return bool(isinstance(pr, dict) and pr.get("merged_at") and trunk and pr.get("base") == trunk)


# the fork check needs isCrossRepository: added here only when the installed gitstate's own list lacks it
SLICE_PR_FIELDS = gs.PR_FIELDS + ",headRefOid" + (
    "" if "isCrossRepository" in gs.PR_FIELDS.split(",") else ",isCrossRepository"
)


# A slice's `branch` and `base-sha` cells sit in a committed file a pull request or an agent can change, and
# both reach git as arguments: `base-sha` bare (`git log <base-sha>..HEAD`; `--output=x` would write a file),
# `branch` in the orchestrator's and the lead's git commands. A commit id is lowercase hex of 7 to 64 (sha-256)
# characters; a branch is a name `git check-ref-format --branch` takes that cannot be read as an option.
SHA_RE = re.compile(r"[0-9a-f]{7,64}")
BRANCH_BAD_RE = re.compile(r"[\x00-\x20\x7f~^:?*\[\\]|\.\.|@\{|//|^[-/.]|/\.|\.lock(?:/|$)|[/.]$")
# The cell also reaches shell lines, not only git: the run texts paste `<branch>` into commands an agent runs
# (run-dispatch.md), and a name git takes may still hold `$`, a backtick, `;`, `&`, `|`, `<`, `>`, brackets, `!`,
# `#` or a quote. Only letters of any script, digits and `_ . - / + = , @` are kept.
BRANCH_CHARS_RE = re.compile(r"[\w.\-/+=,@]+")


def sha_ok(value: str) -> bool:
    return SHA_RE.fullmatch(value) is not None


def branch_ok(value: str) -> bool:
    return (
        BRANCH_CHARS_RE.fullmatch(value) is not None and value != "@" and BRANCH_BAD_RE.search(value) is None
    )


def slice_git_cell(row: dict[str, str], key: str) -> str:
    """A slice's `branch` (its default `feature/<id>` when empty) or `base-sha` (empty allowed), as a command
    hands it to git or to an agent: RoadmapError naming the slice and the cell when the value is neither.
    Read-only paths (the board's poll, `status`) read a bad value as not known instead (`sha_ok`, `branch_ok`)."""
    if key == "branch":
        value = row["branch"] or f"feature/{row['id']}"
        if not branch_ok(value):
            raise RoadmapError(
                f"slice {row['id']}: branch={value!r} is not a branch name git takes, or starts with '-' or holds a character "
                f"other than letters, digits and _ . - / + = , @; "
                f"fix it with `set slice {row['id']} branch=<name>`"
            )
        return value
    value = row["base-sha"]
    if value and not sha_ok(value):
        raise RoadmapError(
            f"slice {row['id']}: base-sha={value!r} is not a commit id (7 to 64 lowercase hex characters); "
            f"fix it with `set slice {row['id']} base-sha=<sha>`"
        )
    return value


def descends_from(commit: Any, base_sha: str, root: Path) -> bool:
    """`commit` is `base_sha` or a descendant of it; False when either is missing or unknown (a `base_sha` that
    is no commit id is unknown)."""
    return bool(commit and base_sha) and sha_ok(base_sha) and gs._is_ancestor(base_sha, str(commit), root)


def fetch_slice_pr(branch: str, root: Path, base_sha: str) -> dict[str, Any] | None:
    """gitstate's PR record plus `head_oid` and `cross_repo`, chosen only among the PRs this
    slice owns, filtered before `select_pr` picks one:
    - not from a fork: a fork's PR on a same-named head into the trunk is not this slice's;
    - head descending from the row's `base-sha`: roadgit never deletes a feature branch after a
      merge, so a PR from an earlier life of `feature/<id>` is not this slice's. No `base-sha` means the slice
      was never dispatched (run records it before any branch exists), so no PR is its own."""
    proc = gs._run(
        ["gh", "pr", "list", "--head", branch, "--state", "all", "--json", SLICE_PR_FIELDS, "--limit", "5"], root
    )
    records = [
        r for r in gs._pr_records(proc.stdout if proc.returncode == 0 else "")
        if isinstance(r, dict) and not r.get("isCrossRepository")
        and descends_from(r.get("headRefOid"), base_sha, root)
    ]
    chosen = gs.select_pr(records)
    if chosen is None:
        return None
    raw = next((r for r in records if r.get("number") == chosen.get("number")), {})
    return {**chosen, "head_oid": raw.get("headRefOid"), "cross_repo": bool(raw.get("isCrossRepository"))}


def _pr_for_branch(branch: str, root: Path, use_gh: bool, base_sha: str) -> dict[str, Any] | None | str:
    """None means gh looked and found no PR of this slice; without gh nothing is known."""
    if not use_gh:
        return "unknown"
    if not branch:
        return None
    return fetch_slice_pr(branch, root, base_sha)


def branch_merged(branch: str, base_sha: str, trunk_ref: str, root: Path) -> bool:
    """A slice branch merged into `trunk_ref` without gh: the branch exists, `base_sha` is
    set, the branch is an ancestor of `trunk_ref`, and its head moved past the cut.

    A freshly cut branch is an ancestor too, so merged means the head differs from the cut.
    The head must also descend from the cut: an earlier, merged life of the same
    feature/<id> (roadgit never deletes a feature branch after a merge) is an ancestor of the
    trunk as well."""
    local = f"refs/heads/{branch}"
    if not (branch and base_sha and gs._ref_exists(local, root)):
        return False
    head = gs._git_out(["rev-parse", local], root)
    return (
        gs._is_ancestor(local, trunk_ref, root) and head is not None and head != base_sha
        and descends_from(head, base_sha, root)
    )


def gather_slice_facts(
    row: dict[str, str], root: Path, trunk: str | None, trunk_ref: str | None,
    worktrees: list[dict[str, Any]], use_gh: bool, merged_ids: set[str], wave: int,
    plan_root: Path | None = None, plan_ref: str | None = None, now: float | None = None,
) -> dict[str, Any]:
    """Facts of one slice, judged in `root` against `trunk`. The plan is looked up in
    `plan_root` at `plan_ref` (default: `root`, `trunk_ref`): an other-repo slice's plan lives
    in the owning repository, its branch and PR in the other one. `now` dates the heartbeat age."""
    if plan_root is None:
        plan_root, plan_ref = root, trunk_ref
    branch = row["branch"] or (f"feature/{row['id']}" if row["worktree"] else "")
    if not branch_ok(branch):  # a cell that is no branch name is not known: never a git or gh argument
        branch = ""
    registered = next(
        (wt for wt in worktrees if row["worktree"] and gs._same_path(Path(wt["path"]), Path(row["worktree"]))),
        None,
    )
    plan_in_trunk = bool(
        row["plan"] and plan_ref
        and gs._git(["cat-file", "-e", f"{plan_ref}:{row['plan']}"], plan_root).returncode == 0
    )
    pr = _pr_for_branch(branch, root, use_gh, row.get("base-sha", ""))
    merged = pr_merged_into(pr, trunk)
    no_base_sha = False
    if not merged and branch and trunk_ref and gs._ref_exists(f"refs/heads/{branch}", root):
        # run records base-sha before the worktree exists; a branch without it cannot be
        # judged (a cut-then-idle branch is an ancestor of a trunk that moved on)
        no_base_sha = not row.get("base-sha")
        merged = branch_merged(branch, row.get("base-sha", ""), trunk_ref, root)
    # raw wiki notes this branch added that the trunk does not have: they reach home only if
    # the branch merges, so a blocked or parked slice strands them
    wiki_notes = 0
    if branch and trunk_ref and not merged and gs._ref_exists(f"refs/heads/{branch}", root):
        added = gs._git_out(
            ["diff", "--name-only", "--diff-filter=A", f"{trunk_ref}...refs/heads/{branch}", "--", f"{WIKI_DIR}/raw"],
            root
        ) or ""
        raw_dir = PurePosixPath(WIKI_DIR) / "raw"
        wiki_notes = sum(
            1 for p in (PurePosixPath(line.strip()) for line in added.splitlines() if line.strip())
            if p.parent == raw_dir and p.suffix == ".md" and p.name != "README.md"
        )
    deps = split_list(row["depends-on"])
    age = heartbeat_age(Path(row["worktree"]), row["id"], now, started=row["started"]) if row["worktree"] else None
    return {
        "plan_in_trunk": plan_in_trunk,
        "worktree_registered": registered is not None,
        "worktree_exists": bool(row["worktree"] and Path(row["worktree"]).is_dir()),
        "pr": pr,
        "merged": merged,
        "no_base_sha": no_base_sha,
        "deps_merged": all(dep in merged_ids for dep in deps),
        "wiki_notes": wiki_notes,
        "in_wave": (row["wave"] or "1").isdigit() and int(row["wave"] or "1") <= wave,
        "age_min": age,
    }


def next_command(state: State, statuses: dict[str, str]) -> str:
    """Run is the re-entry for every phase before done: it plans, derives the manifest and
    launches as needed. A running roadmap stays on run while any slice it builds, in this
    repository or another, of any wave is open. An intake stays on intake while any work slice
    is still discussing."""
    status = state.header["status"]
    if status == "intake":  # setup only once every work slice is settled; unknown statuses hold nothing
        discussing = [row["id"] for row in state.slices if is_work(row) and statuses.get(row["id"]) == "discussing"]
        return "/roadmap:intake" if discussing else "/roadmap:setup"
    if status in ("setup", "planning", "manifest", "tuning"):
        return "/roadmap:run"
    if status == "merged":
        return "/roadmap:done"
    if status == "running":
        open_work = [
            row["id"] for row in state.slices
            if is_work(row) and statuses.get(row["id"]) not in ("merged", "parked")
        ]
        return "/roadmap:run" if open_work else "/roadmap:done"
    return "none"


def require_home(state: State, root: Path) -> None:
    if not is_mine(state, root):
        owner = taken_over_here(state.slug, root)
        if owner is not None:
            raise RoadmapError(TAKEN_OVER.format(slug=state.slug, label=owner_name(*owner)))
        raise _not_owner(state)
    home = Path(state.header["home"])
    if not home.is_dir() or not gs._same_path(home, root):
        raise RoadmapError(f"not home: run this from {state.header['home']} (you are in {root.as_posix()})")


def _use_gh(root: Path, use_gh: bool) -> bool:
    return use_gh and gh_ready(root)


def slice_root(state: State, root: Path, slice_id: str) -> tuple[Path, str, str | None]:
    """Where a slice's git and gh calls run, and the trunk its PR targets: (root, trunk,
    trunk_ref). The owning repository for lane `repo`; the Repos row's home and trunk for
    `other:<name>`. `trunk_ref` is None when the home is missing or the trunk does not resolve."""
    row = slice_row(state, slice_id)
    name = slice_repo(row)
    if not name:
        trunk = gs.detect_trunk(root, gs.detect_main_branch(root))["trunk"]
        return root, trunk, gs.resolve_trunk_ref(trunk, root)
    repo = next((r for r in state.repos if r["name"] == name), None)
    if repo is None:
        raise RoadmapError(f"slice {slice_id}: repo {name} not in Repos; run repos add {name} --path <p>")
    if not repo["home"]:
        raise RoadmapError(f"slice {slice_id}: repo {name} has no home in Repos; run repos add {name} --path <p>")
    home = Path(repo["home"])
    ok = bool(repo["home"]) and home.is_dir()
    return home, repo["trunk"], gs.resolve_trunk_ref(repo["trunk"], home) if ok else None


def gather_repo_facts(state: State, use_gh: bool) -> list[dict[str, Any]]:
    """One entry per Repos row: its home fetched once, its trunk ref, worktrees and gh. A
    missing home is reported (`home_ok` false), never raised."""
    facts: list[dict[str, Any]] = []
    for repo in state.repos:
        home = Path(repo["home"])
        ok = bool(repo["home"]) and home.is_dir()
        if ok:
            fetch_origin(home)
        facts.append({
            "name": repo["name"], "path": repo["path"], "trunk": repo["trunk"],
            "trunk_ref": gs.resolve_trunk_ref(repo["trunk"], home) if ok else None,
            "home": home.as_posix() if repo["home"] else "", "home_ok": ok,
            "gh": "ok" if ok and _use_gh(home, use_gh) else "unavailable",
            "worktrees": gs.parse_worktrees(gs._git_out(["worktree", "list", "--porcelain"], home) or "") if ok else [],
        })
    return facts


def gather_status(
    root: Path, slug: str | None, live_ids: list[str] | None, use_gh: bool, now: float | None = None,
    with_lease: bool = False, launchers: bool = True,
) -> dict[str, Any]:
    """Every derived fact the commands and the board read. The board imports this and calls it
    in-process, so every field is built here, never in `_dispatch`. `now` dates the heartbeat.
    `launchers=False` (the board: a detached process, not the session's) takes no process list
    and gives every slice `launcher` None."""
    state = load_state(root, slug)
    clock = time.time() if now is None else now
    home = Path(state.header["home"])
    main_branch = gs.detect_main_branch(root)
    trunk_info = gs.detect_trunk(root, main_branch)
    fetch_origin(root)
    trunk_ref = gs.resolve_trunk_ref(trunk_info["trunk"], root)
    worktrees = gs.parse_worktrees(gs._git_out(["worktree", "list", "--porcelain"], root) or "")
    gh_ok = _use_gh(root, use_gh)
    wave = int(state.header["wave"] or "1")
    stale_after = parse_duration(state.header["stale-after"])
    repos = gather_repo_facts(state, use_gh)
    repo_by_name = {r["name"]: r for r in repos}
    slices: list[dict[str, Any]] = []
    statuses: dict[str, str] = {}
    codex = codex_results(state)
    # the watcher's lease: always read (the agents' `lost` needs it); `payload["watcher"]` only with --live
    # or `with_lease` (the board, which passes no lead ids)
    lease = read_watch_lease(watch_lease_path(root, state.slug), full=True)
    watcher = watcher_facts(root, state.slug, clock, lease)  # `mine` is filled below, from the one process list

    def facts_for(row: dict[str, str]) -> dict[str, Any]:
        name = slice_repo(row)
        if not name:
            return gather_slice_facts(row, root, trunk_info["trunk"], trunk_ref, worktrees, gh_ok, set(), wave, now=clock)
        repo = repo_by_name.get(name)
        if repo is None or not repo["home_ok"]:
            # nowhere to look: no branch, PR or merge is known; the plan still is (it is ours)
            f = gather_slice_facts(
                row, root, None, None, [], False, set(), wave, plan_root=root, plan_ref=trunk_ref, now=clock
            )
            return {**f, "pr": None, "repo_missing": True}
        home_path = Path(repo["home"])
        return gather_slice_facts(
            row, home_path, repo["trunk"], repo["trunk_ref"], repo["worktrees"], repo["gh"] == "ok", set(), wave,
            plan_root=root, plan_ref=trunk_ref, now=clock,
        )

    def extended_until(name: str, age: int | None) -> float | None:
        if age is None or age <= stale_after:  # only a silent agent is ever extended: no file to read
            return None
        return extension_until(home, state.slug, name, age, clock)

    # two passes: merged first, so deps_merged sees every merged slice regardless of table order
    facts_by_id = {row["id"]: facts_for(row) for row in state.slices}
    merged_ids = {sid for sid, f in facts_by_id.items() if f["merged"]}
    repo_of = {row["id"]: slice_repo(row) for row in state.slices}
    open_ids = {sid for sid, g in facts_by_id.items() if isinstance(g["pr"], dict) and g["pr"].get("state") == "OPEN"}
    for row in state.slices:
        f = facts_by_id[row["id"]]
        # per-slice: a dependency is satisfied when merged into the trunk. integrate: slice PRs
        # stay open until /roadgit:integrate, so a dependency is satisfied once its PR is open (the
        # dependent is then cut from the dependency's head) or it is merged. That holds
        # only between this repository's slices: other-repo slices are always per-slice, and an
        # edge across repositories counts only a merge (no shared history to build on).
        done_ids = merged_ids | (
            {sid for sid in open_ids if repo_of[sid] == "" and repo_of[row["id"]] == ""}
            if state.header["merge-policy"] == "integrate" else set()
        )
        f["deps_merged"] = all(dep in done_ids for dep in split_list(row["depends-on"]))
        f["intake"] = state.header["status"] == "intake"
        f["context_settled"] = context_settled(state.context.get(row["id"], ""))
        status = derive_status(row, f)
        statuses[row["id"]] = status
        pr = f["pr"] if isinstance(f["pr"], dict) else None
        # an empty worktree cell is no worktree: Path("") would be the cwd
        worktree = Path(row["worktree"]) if row["worktree"] else None
        slices.append({
            **row, "repo": repo_of[row["id"]], "status": status, "flags": derive_flags(
                row, f, stale_after, live_ids, watcher["live"],
                lease_grace(_minute_stamp(row["started"]) if row["started"] else None, lease, clock),
            ),
            # the end (epoch seconds) of a watchdog extension that runs now, else None
            "extended_until": extended_until(f"lead-{row['id']}", f["age_min"]) if status == "building" else None,
            "age_min": f["age_min"], "pr": f["pr"] if f["pr"] == "unknown" else (pr or None),
            "pr_number": pr.get("number") if pr else None, "pr_url": pr.get("url") if pr else None,
            "deps_merged": f["deps_merged"],
            "wiki_notes": f["wiki_notes"],
            "heartbeat": (
                heartbeat_series(worktree, row["id"], row.get("base-sha", ""), clock) if worktree
                else heartbeat_buckets([], clock)
            ),
            "tasks": checklist_progress(worktree, row["id"]) if worktree else {"done": 0, "total": 0},
            # the implementers and the reviewer the lead's checklist shows running: [{name, since}]
            "helpers": checklist_helpers(worktree, row["id"], row["started"]) if worktree and status == "building" else [],
            "codex_result": codex.get(row["id"], ""),
            # live from the lead's checklist while it builds, else what its report stored
            "model": (checklist_model(worktree, row["id"]) if worktree and status == "building" else "") or row["model"],
            # {cause, retry_after, due} while the slice is paused, else None (`due` filled below)
            "paused": pause_of(row["blocked"]) if status == "paused" else None,
            # {state: resolving|question, branch, question, recommended, answer} while a blocked slice carries
            # a cut text (an agent merges at the branch cut, or the owner is asked), else None; `answer`
            # is the owner's stored answer (`cut_answer_of`), None when there is none
            "cut": cut_with_answer(state, row["id"], cut_of(row["blocked"])) if status == "blocked" else None,
        })
    # whose lead a building slice's is (`this` | `other` | `gone`, None without a `launched` line):
    # the process list is taken once, and only when a building slice has such a line
    looked_up = {item["id"] for item in slices
                 if launchers and item["status"] == "building" and launched_by(state, item["id"])}
    # the watcher's `mine` shares that list: only when `watcher` is shown and its lease names a launcher
    watcher_shown = live_ids is not None or with_lease
    whose_watcher = launchers and watcher_shown and lease is not None and lease.get("launcher") is not None
    # a go given in plain words shares it too: only while a `go: spoken by=<identity>` line is open
    spoken_by = spoken_go_by(state) if launchers else None
    whose_go = spoken_by is not None and spoken_by != "unknown"
    process_list = _process_snapshot(set()) if looked_up or whose_watcher or whose_go else None
    for item in slices:
        item["launcher"] = launcher_of(state, item["id"], process_list) if item["id"] in looked_up else None
    if whose_watcher:
        watcher["mine"] = watcher_mine(lease, process_list)
    counts = {name: sum(1 for s in statuses.values() if s == name) for name in SLICE_STATUSES}
    # a paused slice may be relaunched (`due`) once its retry minute has come and a lead slot is free
    free_slots = effective_concurrency(state) - counts["building"] - len(open_planners(state, statuses))
    moment = datetime.fromtimestamp(clock)
    for item in slices:
        if item["paused"] is not None:
            item["paused"]["due"] = free_slots > 0 and pause_retry_passed(item["paused"], moment)
    work_rows = [row for row in state.slices if is_work(row)]
    log_lines = [line for line in state.sections.get("Log", "").splitlines() if line.strip()]
    readiness = gate_states(state, {sid for sid, s in statuses.items() if s == "merged"})
    holds = close_holds(state, {sid for sid, s in statuses.items() if s == "merged"})
    links = look_at_links(state)
    payload = {
        "slug": state.slug, "status": state.header["status"], "home": state.header["home"],
        "home_ok": home.is_dir() and gs._same_path(home, root), "cwd": root.as_posix(),
        "trunk": trunk_info["trunk"], "trunk_configured": trunk_info["configured"],
        "trunk_missing": trunk_info["missing"], "trunk_ref": trunk_ref,
        "main_branch": main_branch or "main",  # the main the Close lines name, as `you render` does
        "main_checkout": main_checkout(root).as_posix(),  # where /roadmap:done is typed when intake made home
        "gh": "ok" if gh_ok else "unavailable", "wave": wave, "stale_after": stale_after,
        "slices": slices,
        "repos": [{k: v for k, v in r.items() if k != "worktrees"} for r in repos],
        # state: waiting | ready | done; waits_for: what a waiting gate waits for, else "";
        # look_at: what the user opens (an absolute path, a URL, the sentence that the slice named none, or the
        # sentence that its path is not there yet), else ""
        "gates": [
            {**g, "open": g["ticked"] != "yes", "state": readiness[g["id"]][0], "waits_for": readiness[g["id"]][1],
             "look_at": look_at_text(g, links.get(g["id"], ""), readiness[g["id"]][0],
                                      look_at_home(state, g, state.header["home"]))}
            for g in state.gates
        ],
        # the user's gates that can be done now and are not ticked
        "gates_ready": [g["id"] for g in state.gates if readiness[g["id"]][0] == "ready" and g["owner"] == "user"],
        # at merged, the user's tasks that hold /roadmap:done (`close_holds`): message 1 while any is open
        "close_holds": [g["id"] for g in holds],
        "waiting_on_user": waiting_on_user(state, statuses),
        "waiting_later": waiting_later(state, statuses),
        "counts": counts, "next_command": next_command(state, statuses),
        # the paused slices apart from the blocked ones: neither building nor waiting on a person
        "paused": [{"id": item["id"], **item["paused"]} for item in slices if item["paused"] is not None],
        "merge_policy": state.header["merge-policy"], "integration_branch": state.header["integration-branch"],
        "concurrency": effective_concurrency(state),
        "wiki": wiki_facts(root),
        "changelog": changelog_file(root),  # the repo's changelog, or None: never created
        "attention": {
            "stale": sum(1 for item in slices if "stale" in item["flags"]),
            # a cut agent resolving a merge conflict is not waiting on a person
            "blocked": counts["blocked"] - sum(
                1 for item in slices if item["cut"] is not None and item["cut"]["state"] == "resolving"
            ),
            # the open slice and release gates, and at merged the advisory tasks that hold the close (never one twice)
            "gates": sum(1 for g in state.gates if g["ticked"] != "yes" and g.get("kind") in ("slice", "release"))
            + sum(1 for g in holds if g["kind"] == "advisory"),
        },
        "board_url": board_header(state)[0] or None,
        "preview_url": state.header["preview-url"] or None,
        "tune_round": int(state.header.get("tune-round") or 0),
        **release_pending_facts(root, state.header["status"]),
        "home_created": state.header.get("home-created") == "yes",
        "you_path": you_path(root, state.slug).resolve().as_posix(),
        "marker": marker_read(root),
        "log_tail": log_lines[-20:],
        "wave_done": all(
            statuses[row["id"]] in ("merged", "parked") for row in work_rows if int(row["wave"] or "1") <= wave
        ),
        # slices the run builds only: a parked slice's wave never runs, so it is never the last wave
        "last_wave": max((int(row["wave"] or "1") for row in work_rows), default=1),
    }
    if live_ids is not None or with_lease:
        # {live, pid, age_min, gh, mine} of the watcher's lease: live means a session runs this roadmap,
        # mine that it is this one
        payload["watcher"] = watcher
    # every running agent: leads from their rows, the rest from the Log's agent records; `lost` needs the lease
    payload["agents"] = gather_agents(
        state, statuses, bool(watcher["live"]), clock, {item["id"]: item["age_min"] for item in slices},
        lease["written"] if lease is not None else None, {item["id"]: item["helpers"] for item in slices},
    )
    lead_extended = {item["id"]: item["extended_until"] for item in slices}
    for entry in payload["agents"]:
        entry["extended_until"] = (
            lead_extended.get(entry["subject"]) if entry["role"] == "lead" else extended_until(entry["name"], entry["age"])
        )
    integration = integration_steps(state)
    if integration is not None:  # the header wave's steps, parsed from the Log; absent when none ran this round
        payload["integration"] = integration
    # {on, section, since}: the go switch from the Log; `spoken`: a go given in plain words holds for this process
    payload["standing_go"] = {**standing_go(state), "spoken": spoken_go_of(spoken_by, process_list)}
    # {at, minutes} while this roadmap's session came back from a usage limit under 60 minutes ago, else None
    payload["limit_back"] = limit_back_fact(state, clock)
    # {name: value}: the steps done once (`mark`) that a re-entry does not repeat; {} for a released state
    payload["marks"] = marks_of(state)
    # {slice id: [test ids]}: what each slice's last lead report named flaky; {} for a released state
    payload["flaky"] = flaky_of(state)
    payload["models"] =roadmap_models(state)  # {top, builder, source}: tier names, never model names
    payload["map_ascii"] = render_ascii_map(payload)
    return payload


# --------------------------------------------------------------------------
# maps
# --------------------------------------------------------------------------

# Node ids the Mermaid map uses itself, plus Mermaid keywords that break a flowchart as ids.
_MERMAID_RESERVED = frozenset({
    "main", "trunk", "integ", "gates", "end", "subgraph", "graph", "flowchart", "direction",
    "style", "class", "classdef", "click", "linkstyle", "default", "call", "href",
})


def _mermaid_id(ident: str) -> str:
    """A slice or gate id as a safe Mermaid node id: hyphens can read as edge syntax
    (`a--b`, `a- -->`), and an id equal to a keyword or a fixed node would collide."""
    node = ident.replace("-", "_")
    return f"n_{node}" if node in _MERMAID_RESERVED else node


def _slice_parts(item: dict[str, Any]) -> list[str]:
    parts = [item["status"]]
    if item["status"] == "building" and item.get("age_min") is not None:
        parts.append(f"{item['age_min']}m")
    parts.extend(item.get("flags", []))
    return parts


def _waits_on(item: dict[str, Any], merged: set[str]) -> list[str]:
    if item.get("deps_merged"):
        return []
    return [dep for dep in split_list(item.get("depends-on", "")) if dep not in merged]


def render_ascii_map(payload: dict[str, Any]) -> str:
    trunk = payload["trunk"]
    lines: list[str] = []
    if trunk == "main":
        lines.append("main (trunk, deploys)")
        indent = ""
    else:
        lines.append("main (deploys)")
        lines.append(f"└─ {trunk} (trunk)")
        indent = "   "
    if payload.get("merge_policy") == "integrate":
        lines.append(f"{indent}└─ {payload.get('integration_branch')} (integration)")
        indent += "   "
    slices = payload["slices"]
    merged = {s["id"] for s in slices if s["status"] == "merged"}
    for index, item in enumerate(slices):
        branch = "└─" if index == len(slices) - 1 else "├─"
        label = " ".join(_slice_parts(item)).ljust(15)
        tail = ""
        if item["status"] in ("building", "pr-open", "blocked", "paused") and item.get("branch"):
            tail = f" {item['branch']}"
            if item.get("pr_number"):
                tail += f"  PR #{item['pr_number']}"
        elif item["status"] == "queued":
            waits = _waits_on(item, merged)
            tail = f" waits: {', '.join(waits)}" if waits else ""
        name = item["id"] + (f" [{item['repo']}]" if item.get("repo") else "")
        lines.append(f"{indent}{branch} {name.ljust(8)} {label}{tail}".rstrip())
    gates = [
        f"{g['id']} [{' ' if g['open'] else 'x'}] {g['lane']}"
        + (f" -> {', '.join(gate_blocks(g))}" if gate_blocks(g) else "")
        for g in payload.get("gates", [])
    ]
    if gates:
        lines.append("gates: " + " · ".join(gates))
    return "\n".join(lines)


def render_mermaid_map(payload: dict[str, Any]) -> str:
    trunk = payload["trunk"]
    out = ["```mermaid", "flowchart LR"]
    if trunk == "main":
        out.append('  trunk["main · trunk · deploys"]')
    else:
        out.append('  main["main · deploys"]')
        out.append(f'  trunk["{trunk} · trunk"]')
        out.append('  trunk -->|"/roadmap:done"| main')
    base = "trunk"
    if payload.get("merge_policy") == "integrate":
        out.append(f'  integ["{payload.get("integration_branch")} · integration"]')
        out.append("  trunk -->|cut| integ")
        out.append("  integ -->|PR| trunk")
        base = "integ"
    for item in payload["slices"]:
        node = _mermaid_id(item["id"])
        out.append(f'  {node}["{item["id"]} · {" · ".join(_slice_parts(item))}"]')
        if item["status"] != "parked":
            out.append(f"  {base} -->|cut| {node}")
            out.append(f"  {node} -->|PR| {base}")
        for dep in split_list(item.get("depends-on", "")):
            out.append(f"  {_mermaid_id(dep)} -.->|dep| {node}")
    gates = payload.get("gates", [])
    if gates:
        out.append("  subgraph gates")
        for g in gates:
            out.append(f'    {_mermaid_id(g["id"])}["{g["id"]} · {g["lane"]} · {"open" if g["open"] else "done"}"]')
        out.append("  end")
        for g in gates:
            for blocked in gate_blocks(g):
                out.append(f"  {_mermaid_id(g['id'])} -.->|blocks| {_mermaid_id(blocked)}")
    out.append("```")
    return "\n".join(out)


def _checklist_free(gate: dict[str, str]) -> str:
    """The Pre-flight checklist's `blocks:` words for a gate that holds no slice."""
    return "none, after the release" if parse_ready_when(gate.get("ready-when", ""))[0] == "released" else "done only"


def write_map_section(state: State, payload: dict[str, Any]) -> None:
    state.sections["Map"] = render_mermaid_map(payload)


# --------------------------------------------------------------------------
# rules section (project CLAUDE.md)
# --------------------------------------------------------------------------

REFERENCES = Path(__file__).resolve().parents[1] / "references"
# the file `rules install` and `rules retire` write, at the repository's root
RULES_FILE = "CLAUDE.md"
RULES_HEADING = "## Roadmap sessions"
PERMANENT_MARK = "(permanent)"
# one roadmap's line of the section (`- Roadmap <slug>: state in ...; home is <home>.`), from the template
ROADMAP_LINE_RE = re.compile(r"^- Roadmap (?P<slug>[a-z0-9][a-z0-9-]*): ")
# the section's last line while it holds two or more roadmap lines (teammates' roadmaps on one trunk)
TEAM_RULE_LINE = (
    "- Each roadmap line above names its owner's machine. Work only in the home of the roadmap this installation"
    " owns; `/roadmap:next` says which."
)


def rules_template() -> str:
    path = REFERENCES / "claude-md-section.md"
    if not path.is_file():
        raise RoadmapError(f"missing template {path}")
    return path.read_text(encoding="utf-8")


def display_path(path: Path) -> str:
    """`~/<rest>` for a path under the home folder, so a committed rules line names no user;
    the plain POSIX path otherwise."""
    try:
        rest = path.relative_to(Path.home())
    except ValueError:
        return path.as_posix()
    return "~" if not rest.parts else f"~/{rest.as_posix()}"


def rules_render(slug: str, home: str) -> str:
    """The Roadmap sessions section, with the worktree location from the settings."""
    return Template(rules_template()).substitute(
        slug=slug, home=home, worktrees=display_path(worktrees_dir()),
    ).rstrip("\n") + "\n"


def rules_find(text: str) -> tuple[int, int] | None:
    """[start, end) line indexes of the live section: its heading up to the next ## heading."""
    lines = text.splitlines()
    for start, line in enumerate(lines):
        if line.strip() == RULES_HEADING:
            end = start + 1
            while end < len(lines) and not lines[end].startswith("## "):
                end += 1
            return start, end
    return None


def _bullets(block: str) -> list[str]:
    return [line.rstrip() for line in block.splitlines() if line.startswith("- ")]


def _roadmap_line_slug(line: str) -> str | None:
    """The slug of a section line that is one roadmap's line, else None."""
    match = ROADMAP_LINE_RE.match(line)
    return match.group("slug") if match else None


def _others_line(line: str, slug: str) -> bool:
    """Another roadmap's line, or the team line: neither is this roadmap's to check or replace."""
    other = _roadmap_line_slug(line)
    return (other is not None and other != slug) or line.rstrip() == TEAM_RULE_LINE


def rules_check(text: str, slug: str, home: str) -> dict[str, Any]:
    """The section against the one `slug` renders. Another roadmap's line and the team line are no drift."""
    span = rules_find(text)
    expected = _bullets(rules_render(slug, home))
    if span is None:
        return {"present": False, "permanent_ok": False, "missing": expected, "extra": [], "drift": expected}
    live = _bullets("\n".join(text.splitlines()[span[0]:span[1]]))
    missing = [line for line in expected if line not in live]
    extra = [line for line in live if line not in expected and not _others_line(line, slug)]
    permanent_ok = all(line in live for line in expected if PERMANENT_MARK in line)
    return {
        "present": True, "permanent_ok": permanent_ok, "missing": missing, "extra": extra,
        "drift": missing + extra,
    }


def rules_install(text: str, slug: str, home: str) -> str:
    """Replace the live section with the rendered one, or append it when absent. Every other roadmap's line
    already in the section is kept, after this roadmap's own; with two or more roadmap lines the section ends
    with `TEAM_RULE_LINE`. With one roadmap the result is the rendered section alone, as before."""
    section = rules_render(slug, home)
    span = rules_find(text)
    if span is None:
        body = text.rstrip("\n")
        return (body + "\n\n" if body else "") + section
    lines = text.splitlines()
    before = lines[:span[0]]
    after = lines[span[1]:]
    others = [line.rstrip() for line in lines[span[0] + 1:span[1]] if _roadmap_line_slug(line) not in (None, slug)]
    own = section.rstrip("\n").splitlines()
    if others:
        at = next((n + 1 for n, line in enumerate(own) if _roadmap_line_slug(line) == slug), len(own))
        own = own[:at] + list(dict.fromkeys(others)) + own[at:] + [TEAM_RULE_LINE]
    rebuilt = before + own + ([""] if after and after[0].strip() else []) + after
    return "\n".join(rebuilt).rstrip("\n") + "\n"


def rules_retire(text: str, slug: str | None = None) -> str:
    """Remove the roadmap `slug`'s line. While another roadmap's line remains, nothing else changes, except
    that `TEAM_RULE_LINE` goes when one roadmap line is left. When none remains (or `slug` is None): keep
    the heading and the (permanent) lines, and drop the roadmap-specific ones."""
    span = rules_find(text)
    if span is None:
        return text
    lines = text.splitlines()
    if slug is not None:
        inside = range(span[0] + 1, span[1])
        left = [n for n in inside if _roadmap_line_slug(lines[n]) not in (None, slug)]
        if left:
            drop = {n for n in inside if _roadmap_line_slug(lines[n]) == slug}
            if len(left) == 1:
                drop |= {n for n in inside if lines[n].rstrip() == TEAM_RULE_LINE}
            kept = [line for n, line in enumerate(lines) if n not in drop]
            return "\n".join(kept).rstrip("\n") + "\n"
    section = [lines[span[0]]] + [
        line for line in lines[span[0] + 1:span[1]] if PERMANENT_MARK in line
    ]
    rebuilt = lines[:span[0]] + section + ([""] if span[1] < len(lines) else []) + lines[span[1]:]
    return "\n".join(rebuilt).rstrip("\n") + "\n"


def _read_text_keep_newline(path: Path) -> tuple[str, str]:
    """Text with LF line endings, plus the file's own newline so a write keeps CRLF files CRLF."""
    if not path.is_file():
        return "", "\n"
    raw = path.read_bytes().decode("utf-8")
    return raw.replace("\r\n", "\n"), ("\r\n" if "\r\n" in raw else "\n")


def _read_claude_md(path: Path) -> tuple[str, str]:
    return _read_text_keep_newline(path)


# --------------------------------------------------------------------------
# marker (git config roadmap.open) and registry (<data dir>/roadmaps.json)
# --------------------------------------------------------------------------

MARKER_KEY = "roadmap.open"
REGISTRY_LOCK_WAIT_S = 5.0


def _marker_config(root: Path) -> Path | None:
    """The repository's common config file, shared by every worktree; None when `root` is not
    the top of a git checkout (a folder inside another repository never writes that one's)."""
    top = gs._git_out(["rev-parse", "--show-toplevel"], root) if root.is_dir() else None
    if top is None or not gs._same_path(Path(top), root):
        return None
    common = gs._git_out(["rev-parse", "--git-common-dir"], root)
    if not common:
        return None
    path = Path(common)
    return (path if path.is_absolute() else root / path).resolve() / "config"


def marker_value(state: State) -> str:
    return f"{state.slug} {state.header['status']} {state.header['home']}"


def marker_write(state: State, root: Path) -> None:
    config = _marker_config(root)
    if config is None:
        return
    # --replace-all: a key that holds several values (two `--add`s) makes a plain set fail
    proc = gs._git(["config", "--file", str(config), "--replace-all", MARKER_KEY, marker_value(state)], root)
    if proc.returncode != 0:
        raise RoadmapError(f"git config {MARKER_KEY} failed: {proc.stderr.strip()}")


def marker_read(root: Path) -> dict[str, str] | None:
    """`{slug, status, home}` from the marker; the home may hold spaces, slug and status never."""
    try:
        config = _marker_config(root)
        if config is None:
            return None
        value = gs._git_out(["config", "--file", str(config), "--get", MARKER_KEY], root)
    except (OSError, gs.GitStateError):
        return None
    parts = (value or "").split(" ", 2)
    if len(parts) != 3 or not all(parts):
        return None
    return {"slug": parts[0], "status": parts[1], "home": parts[2]}


def marker_clear(root: Path, slug: str | None = None) -> None:
    """Unset the marker and drop the registry entry of every value it holds (a key that
    something outside the tool `--add`ed holds several), plus `slug`'s. Never raises: no marker,
    no registry file, a corrupt registry and a folder outside git are all quiet."""
    try:
        config = _marker_config(root)
        if config is None:
            values: list[str] = []
        else:
            listed = gs._git(["config", "--file", str(config), "--get-all", MARKER_KEY], root)
            values = listed.stdout.splitlines() if listed.returncode == 0 else []
        targets = {(parts[0], parts[2]) for parts in (v.split(" ", 2) for v in values) if len(parts) == 3}
        slugs = {target_slug for target_slug, _ in targets} | ({slug} if slug else set())
        homes = {target_home for _, target_home in targets}
        if config is not None:
            gs._git(["config", "--file", str(config), "--unset-all", MARKER_KEY], root)  # exit 5: not set
        if slugs:
            repo = _main_repo_name(root)
            registry_mutate(lambda entries: [
                e for e in entries
                if not (e.get("repo") == repo and (e.get("slug") in slugs or e.get("home") in homes))
            ])
    except (OSError, ValueError, RoadmapError, gs.GitStateError):
        pass


def registry_path() -> Path:
    override = os.environ.get("ROADMAP_REGISTRY")
    return Path(override) if override else data_dir() / "roadmaps.json"


def _registry_read(path: Path) -> list[dict[str, Any]]:
    """The entries on disk; a missing or corrupt file reads as none."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    return [entry for entry in data if isinstance(entry, dict)] if isinstance(data, list) else []


def _home_exists(entry: dict[str, Any]) -> bool:
    return bool(entry.get("home")) and Path(str(entry["home"])).is_dir()


def registry_list() -> list[dict[str, Any]]:
    """Read-only: the entries whose home still exists. The file itself is never rewritten here."""
    return [entry for entry in _registry_read(registry_path()) if _home_exists(entry)]


def _lock_file(fd: int, what: str = "registry", wait: float | None = None) -> None:
    deadline = time.monotonic() + (REGISTRY_LOCK_WAIT_S if wait is None else wait)
    while True:
        try:
            if os.name == "nt":
                import msvcrt

                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except OSError:
            if time.monotonic() >= deadline:
                raise RoadmapError(
                    f"{what} lock busy for {(REGISTRY_LOCK_WAIT_S if wait is None else wait):g}s"
                ) from None
            time.sleep(0.02)


def _unlock_file(fd: int) -> None:
    if os.name == "nt":
        import msvcrt

        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_UN)


def registry_mutate(fn: Callable[[list[dict[str, Any]]], list[dict[str, Any]]]) -> None:
    """Under an exclusive lock on `<registry>.lock`: read, apply `fn`, drop entries whose home is
    gone, write `<registry>.tmp-<pid>` and move it over the registry."""
    path = registry_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path.with_name(path.name + ".lock")), os.O_RDWR | os.O_CREAT, 0o644)
    try:
        _lock_file(fd)
        try:
            entries = [entry for entry in fn(_registry_read(path)) if _home_exists(entry)]
            tmp = path.with_name(f"{path.name}.tmp-{os.getpid()}")
            try:
                with tmp.open("w", encoding="utf-8", newline="\n") as handle:
                    handle.write(json.dumps(entries, indent=2) + "\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                for attempt in range(50):  # Windows: a reader holding the file open refuses the move
                    try:
                        os.replace(tmp, path)
                        break
                    except PermissionError:
                        if attempt == 49:
                            raise
                        time.sleep(0.02)
            finally:
                if tmp.exists():
                    tmp.unlink()
        finally:
            _unlock_file(fd)
    finally:
        os.close(fd)


def registry_update(repo: str, slug: str, status: str, home: str, tune_round: int = 0,
                    taken_from: str | None = None) -> None:
    """This installation's entry for `slug` in `repo`, written anew. `taken_from`: the owner id a takeover from
    another machine took the roadmap from (`none` for a file without one), kept in the entry as `taken_from`
    until the next write (`_takeover_unlanded`); no key otherwise."""
    entry: dict[str, Any] = {
        "repo": repo, "slug": slug, "status": status, "home": home, "tune_round": int(tune_round),
        "updated": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    if taken_from is not None:
        entry["taken_from"] = taken_from

    def apply(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
        kept = [e for e in entries if (e.get("repo"), e.get("slug")) != (repo, slug)]
        return [*kept, entry]

    registry_mutate(apply)


def registry_remove(repo: str, slug: str) -> None:
    registry_mutate(lambda entries: [e for e in entries if (e.get("repo"), e.get("slug")) != (repo, slug)])


def track_roadmap(state: State, root: Path, taken_from: str | None = None) -> None:
    """The marker and this machine's registry entry follow the header status (init and every
    `set header status=`). Only a git checkout's top folder is tracked; `released` is written
    like any other status, and only `marker clear` removes either. `taken_from`: given by a takeover
    from another machine only (`registry_update`)."""
    if _marker_config(root) is None:
        return
    marker_write(state, root)
    registry_update(
        _main_repo_name(root), state.slug, state.header["status"], state.header["home"],
        int(state.header.get("tune-round") or 0), taken_from,
    )


# --------------------------------------------------------------------------
# takeover: this installation becomes a roadmap's owner (/roadmap:takeover)
# --------------------------------------------------------------------------

# the values only the machine that ran a roadmap can use: a takeover from another machine empties them
MACHINE_HEADER_KEYS: tuple[str, ...] = ("integration-worktree", "setup-env-source", "board-url", "board-pid")
MACHINE_SLICE_COLUMNS: tuple[str, ...] = ("worktree", "port", "lead-id")
TAKEOVER_NEWER = "update the plugin: roadmap {slug} was written by a newer version"
TAKEOVER_SPANS = "roadmap {slug} spans repositories: takeover is not supported for it yet"


def takeover(root: Path, slug: str, created_home: bool) -> dict[str, Any]:
    """`takeover <slug>`, run from the new home `root` on the trunk after a pull: this installation becomes the
    owner of the roadmap `slug`. On the machine that holds the home, after its id was lost, only the owner changes,
    and every worktree, port and lead id stays. That machine is told by four facts read before anything is written:
    the file's `home` is `root`, this clone's marker names `slug`, the roadmap was not taken from this installation
    (`moved_from_here`), and the marker and the registry entry are not those of a takeover from another machine that
    has not landed (`_takeover_unlanded`: the skill undid its commit). A path alone never tells it: two machines can
    hold one checkout path. Any other takeover is one from another machine: the home moves to `root`, `home-created`
    records `created_home`, and the old machine's values (`MACHINE_HEADER_KEYS`, `MACHINE_SLICE_COLUMNS`, a slice's
    pause) are emptied. Both switch a standing go off (`go off`: it was given for the old machine's run), then append
    `takeover: from <old id> to <new id>` (`none` for a file from before the owner key), save with `takeover=True`
    and track the roadmap here; a takeover from another machine records in the registry entry whom it took the
    roadmap from (`taken_from`). It neither commits nor pushes. When the old machine pushes a change before the
    takeover commit lands, `trunk push` replays the commit, keeps the values it wrote here and switches off again a
    go the old machine switched on, a stale one included (`_keep_takers_values`). Refused, the file unchanged: no
    file for `slug` here, a file this version cannot parse, a roadmap already mine, a released one, one with a Repos
    row, while this installation already runs another open roadmap here, and in a checkout that is not on the trunk
    (the one `trunk push` resolves): its commit would land on that branch and the push would send nothing."""
    path = root / STATE_DIR / f"{validate_id(slug)}.md"
    main_branch = gs.detect_main_branch(root)
    trunk = gs.detect_trunk(root, main_branch)["trunk"] or main_branch
    branch = gs.current_branch(root)
    if trunk and branch != trunk:
        raise RoadmapError(f"takeover runs on the trunk {trunk}: this checkout is on {branch or 'a detached HEAD'}")
    if not path.is_file():
        raise RoadmapError(f"no roadmap {slug} here: no file {STATE_DIR}/{slug}.md in {root.as_posix()}; pull the trunk first")
    text = path.read_text(encoding="utf-8-sig")
    try:
        state = parse_state(text, str(path))
    except RoadmapError:
        raise RoadmapError(TAKEOVER_NEWER.format(slug=slug)) from None
    state.path = path
    state.log_base = _raw_log_lines(state.sections.get("Log", ""))
    old_id, old_label = owner_of(state)
    old_home = state.header.get("home", "")
    # read before anything is written: `track_roadmap` below rewrites the marker
    marker = marker_read(root)
    lost_here = (
        bool(old_home) and Path(old_home).is_dir() and gs._same_path(Path(old_home), root)
        and marker is not None and marker["slug"] == slug and moved_from_here(root, slug) is None
        and not _takeover_unlanded(root, slug, old_id)
    )
    if owns(old_id, old_home, slug, root, closed=state.header["status"] == "released"):
        raise RoadmapError(f"roadmap {slug} is already yours: there is nothing to take over")
    if state.header["status"] == "released":
        raise RoadmapError(f"roadmap {slug} is released: there is nothing to take over")
    if state.repos:
        raise RoadmapError(TAKEOVER_SPANS.format(slug=slug))
    others = [item["slug"] for item in local_roadmaps(root) if item["mine"] and item["open"] and item["slug"] != slug]
    if others:
        raise RoadmapError(
            f"this installation already runs roadmap {others[0]} here: close it before you take over roadmap {slug}"
        )
    new_id = installation_id()
    state.header["owner"] = f"{new_id} {owner_label(root)}"
    if not lost_here:
        state.header["home"] = root.resolve().as_posix()
        state.header["home-created"] = "yes" if created_home else "no"
        for key in MACHINE_HEADER_KEYS:
            state.header[key] = ""
        for row in state.slices:
            for column in MACHINE_SLICE_COLUMNS:
                row[column] = ""
            if pause_of(row["blocked"]) is not None:  # a pause waits for a lead of the old machine: dispatched here
                row["blocked"] = ""
    go_off(state)  # a standing go was given for the old machine's run: `go: off` when its last go line says on
    append_log(state, f"takeover: from {old_id or 'none'} to {new_id}")
    save_state(state, takeover=True)
    track_roadmap(state, root, None if lost_here else old_id or "none")
    return {
        "slug": slug, "from": owner_name(old_id, old_label), "status": state.header["status"],
        "home": state.header["home"],
    }


NO_ROADMAP = "no open roadmap in this repository"


def _trunk_copy_released(root: Path, slug: str) -> bool:
    """True when the trunk is not main and `origin/<trunk>`'s copy of the state file reads
    `released`: the close commit lands on the trunk only, so main's copy reads `merged` until
    the next release. Offline: it reads the remote ref as it stands, and a `git fetch`
    refreshes what it sees. The copy is sketched, never parsed; any failure to read it is False."""
    try:
        main_branch = gs.detect_main_branch(root)
        trunk = gs.detect_trunk(root, main_branch)["trunk"]
        if not trunk or trunk == main_branch:
            return False
        ref = f"refs/remotes/origin/{trunk}:{STATE_DIR}/{slug}.md"
        text = gs._git_out(["show", ref], root)
        if text is None:
            return False
        copy = sketch_roadmap(text, slug)  # read as a teammate's file would be: never parse_state
        return copy["status"] == "released" and not copy["unreadable"]
    except (RoadmapError, gs.GitStateError, OSError, ValueError, KeyError):
        return False


def origin_roadmaps(root: Path, trunk: str) -> list[dict[str, Any]]:
    """Every state file of `origin/<trunk>`, sketched (see `sketch_roadmap`); none when the ref is missing."""
    ref = f"refs/remotes/origin/{trunk}"
    try:
        if not gs._ref_exists(ref, root):
            return []
        listed = gs._git_out(["ls-tree", "--name-only", ref, f"{STATE_DIR}/"], root) or ""
        sketches = []
        for name in listed.splitlines():
            slug = PurePosixPath(name).stem
            if not is_state_name(name) or not ID_RE.match(slug):
                continue
            text = gs._git_out(["show", f"{ref}:{name}"], root)
            if text is not None:
                sketches.append(sketch_roadmap(text, slug))
        return sketches
    except (gs.GitStateError, OSError):
        return []


def _sketch_is_mine(sketch: dict[str, Any], root: Path) -> bool:
    """A sketch naming an owner is mine when the id is this installation's. One without the key (from
    before it) is a teammate's unless this checkout's copy of the same slug is mine by `owns`."""
    if sketch["owner_id"]:
        return owns(sketch["owner_id"], sketch["home"], sketch["slug"], root)
    local = root / STATE_DIR / f"{sketch['slug']}.md"
    try:
        mine = sketch_roadmap(local.read_text(encoding="utf-8-sig"), sketch["slug"]) if local.is_file() else None
    except (OSError, ValueError):
        mine = None
    return mine is not None and owns(mine["owner_id"], mine["home"], mine["slug"], root, closed=mine["status"] == "released")


def _teammates_on(root: Path, branch: str | None, main_branch: str | None) -> list[dict[str, Any]]:
    """The roadmaps of `origin/<branch>` this installation does not own. Read from the main branch while
    `origin/dev` exists, a roadmap whose dev copy reads `released` is left out: main's copy reads `merged`
    until the next release."""
    if not branch:
        return []
    found = [sketch for sketch in origin_roadmaps(root, branch) if not _sketch_is_mine(sketch, root)]
    if branch == main_branch and branch != "dev" and found:
        closed = {sketch["slug"] for sketch in origin_roadmaps(root, "dev") if sketch["status"] == "released"}
        found = [sketch for sketch in found if sketch["slug"] not in closed]
    return found


def _holds_open(sketches: list[dict[str, Any]]) -> bool:
    return any(sketch["open"] for sketch in sketches)


def teammate_roadmaps(root: Path, trunk: str | None = None, fetch: bool = False) -> dict[str, Any]:
    """The roadmaps on origin that this installation does not own, read with `sketch_roadmap`, and
    `ids`, every slice id of the open ones. The branch read: `trunk`, else the configured trunk, else
    `dev` when `origin/dev` holds an open teammate's roadmap, else the main branch; `trunk` in the
    payload is that branch when it holds an open one. With a trunk given or configured, `other_trunk`
    is the other of `dev` and the main branch when it holds an open one, and `other_roadmaps` the open
    roadmaps there, read the same way (empty otherwise). `fetch`: a `git fetch` first, whose failure
    leaves the refs already here."""
    payload: dict[str, Any] = {"trunk": None, "other_trunk": None, "roadmaps": [], "ids": [], "other_roadmaps": []}
    try:
        if not gs.has_origin(root):
            return payload
        if fetch:
            fetch_origin(root)
        main_branch = gs.detect_main_branch(root)
        if trunk is None:
            detected = gs.detect_trunk(root, main_branch)
            trunk = detected["trunk"] if detected["configured"] else None
    except (gs.GitStateError, OSError):
        return payload
    if trunk:
        chosen, listed = trunk, _teammates_on(root, trunk, main_branch)
        others = [name for name in dict.fromkeys(("dev", main_branch)) if name and name != trunk]
        for name in others:
            on_other = _teammates_on(root, name, main_branch)
            if _holds_open(on_other):
                payload["other_trunk"] = name
                payload["other_roadmaps"] = [sketch for sketch in on_other if sketch["open"]]
                break
    else:
        on_dev = _teammates_on(root, "dev", main_branch)
        if _holds_open(on_dev):
            chosen, listed = "dev", on_dev
        else:
            chosen, listed = main_branch, _teammates_on(root, main_branch, main_branch)
    payload["trunk"] = chosen if _holds_open(listed) else None
    payload["roadmaps"] = listed
    payload["ids"] = [row["id"] for sketch in listed if sketch["open"] for row in sketch["slices"]]
    return payload


def locate_roadmap(cwd: Path, slug: str | None = None) -> dict[str, Any]:
    """Where this repository's roadmap lives, from any of its checkouts: the marker first, else
    the state file in this checkout. Home need not exist (`home_ok` false). A marker that reads
    `released` is a close that stopped before `marker clear`: `/roadmap:done` resumes it.
    Without a marker, a local file that is not `released` yields to the trunk's copy when that
    copy reads `released` (see `_trunk_copy_released`). A roadmap that origin's trunk says was taken over
    (`taken_over_here`, no fetch) is refused with `TAKEN_OVER`, and the marker that named it is cleared; once
    it is cleared, the roadmap is no longer this checkout's: `NO_ROADMAP` (or `TAKEN_OVER` for its slug). Otherwise
    a marker written by a takeover from another machine that has not landed (`_takeover_unlanded`, read against the
    state file the marker points at) is passed over, never cleared: the checkout is read as if it had none."""
    root = _root(cwd)
    marker = marker_read(root)
    if marker is not None:
        owner = taken_over_here(marker["slug"], root) or moved_from_here(root, marker["slug"])
        if owner is not None:
            marker_clear(root, marker["slug"])
            raise RoadmapError(TAKEN_OVER.format(slug=marker["slug"], label=owner_name(*owner)))
        if _takeover_unlanded(root, marker["slug"], _marked_owner_id(root, marker)):
            marker = None
    state: State | None = None
    if marker is not None:
        home = marker["home"]
        candidate = Path(home) / STATE_DIR / f"{marker['slug']}.md"
        if candidate.is_file():
            try:
                state = load_state(Path(home), marker["slug"])
            except (RoadmapError, OSError, ValueError):
                state = None
        found_slug, status = marker["slug"], marker["status"]
    else:
        local = local_roadmaps(root)
        if not local or (len(local) > 1 and all(item["status"] == "released" for item in local)):
            raise RoadmapError(NO_ROADMAP)
        if slug is None and not any(item["mine"] for item in local):  # only teammates' roadmaps here
            raise RoadmapError(NO_ROADMAP)
        state = load_state(root, slug)
        owner = taken_over_here(state.slug, root)
        if owner is not None:
            if slug is None:
                raise RoadmapError(NO_ROADMAP)
            raise RoadmapError(TAKEN_OVER.format(slug=state.slug, label=owner_name(*owner)))
        found_slug, status, home = state.slug, state.header["status"], state.header["home"]
        if status != "released" and _trunk_copy_released(root, found_slug):
            status = state.header["status"] = "released"  # in memory only: the file stays as it is
    home_ok = Path(home).is_dir()
    close_incomplete = marker is not None and status == "released"
    if close_incomplete:
        command = "/roadmap:done"
    elif state is None:  # no state file to read the slices from: the status alone decides
        command = "/roadmap:run" if status == "running" else next_command(
            State(slug=found_slug, header={"status": status}), {}
        )
    elif status in ("running", "intake") and home_ok:
        try:  # the two statuses whose next command depends on the slices' derived statuses
            command = gather_status(Path(home), state.slug, None, use_gh=False)["next_command"]
        except (RoadmapError, OSError, ValueError, gs.GitStateError):
            command = next_command(state, {})
    else:
        command = next_command(state, {})
    this_repo = _main_repo_name(root)
    return {
        "slug": found_slug, "status": status, "home": home, "home_ok": home_ok,
        "state_file": state.path.as_posix() if state is not None and state.path is not None else None,
        "board_url": (board_header(state)[0] or None) if state is not None else None,
        "next_command": command, "close_incomplete": close_incomplete,
        # /roadmap:done removes a home intake created and refuses to run inside it: it is typed
        # from the main checkout then
        "home_created": state is not None and state.header.get("home-created") == "yes",
        "main_checkout": main_checkout(Path(home) if home_ok else root).as_posix(),
        # the close commit is pushed, the release merge is not: /roadmap:done resumes at step 4's merge
        **release_pending_facts(root, status),
        "registry_elsewhere": [entry for entry in registry_list() if entry.get("repo") != this_repo],
        "teammates": open_teammates(root),
    }


def refuse_teammates_ids(root: Path, ids: list[str]) -> None:
    """`init`: a slice id an open teammate's roadmap on origin uses is refused (no fetch)."""
    for item in teammate_roadmaps(root)["roadmaps"]:
        if not item["open"]:
            continue
        for row in item["slices"]:
            if row["id"] in ids:
                raise RoadmapError(
                    f"slice id {row['id']} is used by roadmap {item['slug']}"
                    f" ({owner_name(item['owner_id'], item['owner_label'])}): choose another"
                )


def open_teammates(root: Path) -> list[dict[str, str]]:
    """`{slug, status, owner_label}` of each open roadmap on origin that another installation owns
    (`teammate_roadmaps`, no fetch); the label falls back as in `owner_name`."""
    return [
        {"slug": item["slug"], "status": item["status"],
         "owner_label": owner_name(item["owner_id"], item["owner_label"])}
        for item in teammate_roadmaps(root)["roadmaps"] if item["open"]
    ]


def _marked_owner_id(root: Path, marker: dict[str, str]) -> str | None:
    """The owner id of the state file the marker names, read at the marker's home, else in this checkout, sketched;
    None when neither holds it or it cannot be read."""
    for folder in (Path(marker["home"]), root):
        path = folder / STATE_DIR / f"{marker['slug']}.md"
        if path.is_file():
            try:
                return sketch_roadmap(path.read_text(encoding="utf-8-sig"), marker["slug"])["owner_id"]
            except (OSError, ValueError):
                return None
    return None


def _marked_teammates_roadmap(root: Path) -> dict[str, Any] | None:
    """The open roadmap this clone's marker names when its file names another installation's id: the id
    was lost (the plugin's data folder removed) or the roadmap was taken over. Its sketch, else None."""
    marker = marker_read(root)
    if marker is None:
        return None
    for folder in (Path(marker["home"]), root):
        path = folder / STATE_DIR / f"{marker['slug']}.md"
        if path.is_file():
            try:
                sketch = sketch_roadmap(path.read_text(encoding="utf-8-sig"), marker["slug"])
            except (OSError, ValueError):
                return None
            mine = not sketch["owner_id"] or sketch["owner_id"] == installation_id()
            return None if mine or not sketch["open"] else sketch
    return None


def _unowned_here(root: Path) -> list[str]:
    """The slugs of this checkout's open roadmaps, in file order, that are not this installation's (`owns`), whose
    file names no owner (from before the owner key) and whose home is `root` itself. Two cases look the same on disk:
    this person's own roadmap after the clone was rebuilt (a fresh clone at the same path, an empty data folder), and
    a teammate's seen from the teammate's clone at the same path. A takeover from another machine that has not landed
    here (`_takeover_unlanded`) is left out: that one is known to be a teammate's. So is one closed on origin while
    this copy is not: its copy on `origin/dev` (as `_teammates_on` reads it) or on the trunk (`_trunk_copy_released`)
    reads `released`."""
    found = [
        item["slug"] for item in local_roadmaps(root)
        if item["open"] and not item["mine"] and not item["owner_id"] and item["home"]
        and gs._same_path(Path(item["home"]), root) and not _takeover_unlanded(root, item["slug"], "")
    ]
    if not found:
        return []
    closed = {sketch["slug"] for sketch in origin_roadmaps(root, "dev") if sketch["status"] == "released"}
    return [slug for slug in found if slug not in closed and not _trunk_copy_released(root, slug)]


# --------------------------------------------------------------------------
# next: the whole recovery brief, from any checkout (/roadmap:next)
# --------------------------------------------------------------------------

NEXT_NO_ROADMAP = "No roadmap is open in this repository."
NEXT_NONE_OF_YOURS = "No roadmap of yours is open here. Open: {open}."
NEXT_LOST_ID = (
    "Roadmap {slug} is recorded for another installation ({label}), but its home ({home}) is on this machine."
    " After the plugin was installed again: /roadmap:takeover {slug}."
)
NEXT_NO_OWNER = ("Roadmap {slug} is open in this checkout ({folder}), but its file names no owner:"
                 " it can be yours or a teammate's.")
NEXT_NO_OWNER_TODO = (
    "If you started it on this machine: type /roadmap:takeover {slug} in {folder}.",
    "If it is a teammate's: leave it. Type /roadmap:intake in {folder} to start your own.",
)
NEXT_NO_REPO = "This folder is not inside a git repository."
NEXT_MAYBE_LIVE = "A run may still be working on it in another session."
NEXT_MAYBE_LIVE_TODO = ("Look at the other terminal first; /roadmap:status shows what the run is doing."
                        " Type /roadmap:run in {home} only if no other session is running it.")
_PLANNED_STATUSES = ("setup", "planning", "manifest")


def status_words(status: str, tune_round: int = 0, trunk: str = "") -> str:
    """A status in plain words, as the session-start reminder (hooks/roadmap-open.py) says it."""
    if status == "intake":
        return "being scoped"
    if status in _PLANNED_STATUSES:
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


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _where_sentence(slug: str, status: str, payload: dict[str, Any]) -> str:
    words = status_words(status, int(payload.get("tune_round") or 0), payload.get("trunk") or "")
    holds = payload.get("close_holds") or []
    if status == "merged" and holds:  # the look waits for the tasks that hold the close (message 1)
        words = f"merged, waiting for {_plural(len(holds), 'manual task')}"
    work = [item for item in payload["slices"] if item["lane"] != "parked"]
    if status in ("intake", *_PLANNED_STATUSES):
        return f"Roadmap {slug} is {words}, with {_plural(len(work), 'slice')}."
    built = sum(1 for item in work if item["status"] == "merged")
    building = sum(1 for item in work if item["status"] in ("building", "pr-open"))
    paused = sum(1 for item in work if item["status"] == "paused")
    waiting = len(work) - built - building - paused
    pause_part = f", {paused} paused" if paused else ""
    return f"Roadmap {slug} is {words}: {built} built, {building} building{pause_part}, {waiting} waiting."


def _next_todo(payload: dict[str, Any], status: str, home: str) -> list[str]:
    """What the user does now: the gates ready for them, blocked slices, and at merged either the tasks that hold
    the close (message 1's count and prompt) or the look at the trunk that comes before it, with the `release`
    checks `/roadmap:done`'s question lists."""
    titles = {g["id"]: g["title"] for g in payload["gates"]}
    you = payload["you_path"]
    todo = [
        f"{titles.get(item['id'], item['id'])}: {item['done_when']} ("
        + (f"Look at: {item['look_at'].rstrip('.') if item['look_at'].endswith(LOOK_AT_ASK) else item['look_at']}; "
           if item.get("look_at") else "")
        + f"steps in {you}; then /roadmap:status tick {item['id']})"
        for item in payload["waiting_on_user"]
    ]
    for item in payload["slices"]:
        if item["status"] != "blocked":
            continue
        cut = item["cut"] if "cut" in item else cut_of(item["blocked"])
        if cut is None:
            todo.append(f"{item['title']} is blocked: {item['blocked']}")
        elif cut["state"] == "question":  # the owner's answer; a `resolving` row is with an agent, nobody is needed
            todo.append(
                f"{item['title']} needs your answer on a merge conflict at its cut: {cut['question']}"
                f" Recommended: {cut['recommended']} Reply `cut {item['id']} yes` to do that,"
                f" `cut {item['id']} done` once you resolved it yourself, or `cut {item['id']} <what to do instead>`"
                f" (in a fresh session: /roadmap:run cut {item['id']} <reply>)."
            )
    holds = payload.get("close_holds") or []
    if status == "merged" and holds:
        todo.append(f"{_count_words(len(holds), MESSAGE_1_TASKS)} before you can review it; /roadmap:done waits for"
                    f" them. In a clean Claude session in {home}, paste: `{MESSAGE_PASTE_YOU.format(you=you)}`")
    elif status == "merged":
        look = f"the trunk {payload['trunk']}" + (f" ({payload['preview_url']})" if payload.get("preview_url") else "")
        todo.append(f"Look at the result on {look} first. If it needs changes, type /roadmap:tune in {home} instead.")
        checks = [g["title"] for g in payload["gates"] if g.get("open") and g.get("kind") == "release"]
        if checks:
            todo.append(f"The question of /roadmap:done lists the checks to confirm: {'; '.join(checks)}.")
    return todo


def _gone_quiet(item: dict[str, Any], state_file: Path, stale_after: int, now: float | None = None) -> bool:
    """A building slice with no sign of life inside the stale window: its `stale` flag. With no
    sign-of-life stamp at all (no `started`, no worktree commit, no checklist), it counts as quiet
    only when the state file itself was last written longer ago than the window: missing data
    never offers a second run while the run may still be writing its state."""
    if "stale" in item["flags"]:
        return True
    if item.get("age_min") is not None:
        return False
    try:
        written = state_file.stat().st_mtime
    except OSError:
        return False
    return ((now or time.time()) - written) // 60 > stale_after


def _same_repo(a: Path, b: Path) -> bool:
    try:
        return gs._same_path(main_checkout(a), main_checkout(b))
    except (OSError, gs.GitStateError):
        return False


def _here(session: Path, command: str, folder: str, home: str, home_created: bool) -> bool:
    """This session's folder is the one the command needs. /roadmap:done works from any checkout
    of the repository, except home when intake created it (the close removes that folder)."""
    target = Path(folder)
    if not target.is_dir():
        return False
    if command == "/roadmap:done":
        inside_home = bool(home) and Path(home).is_dir() and gs._same_path(session, Path(home))
        return _same_repo(session, target) and not (home_created and inside_home)
    return gs._same_path(session, target)


def next_brief(cwd: Path, slug: str | None = None) -> dict[str, Any]:
    """`next`: where the roadmap stands, what the user does now, the one command to type and its
    folder, the board, slices gone quiet, and how to pick up after an interrupted session. Reads
    only. `here`: this session's folder is the one the command needs. `unattended`: the configured
    permission mode (`default_mode`) lets a run's agents work without stopping to ask. `go`:
    /roadmap:next may offer to continue into the command in this session (here, and for
    /roadmap:run also unattended). `next` cannot see another session's leads, so every building
    slice is orphaned here: the run counts as `interrupted` only when each building slice has
    also gone quiet (`_gone_quiet`); while one still shows a fresh sign of life, `maybe_live`
    says a run may still be working in another session, and there is no resume and no go. A roadmap this
    clone's marker names but another installation owns, with its home on this machine, is pointed at
    /roadmap:takeover (`NEXT_LOST_ID`) only when it was not taken from this installation (`moved_from_here`) and the
    marker is not that of a takeover from this machine that has not landed (`_takeover_unlanded`); either reads as a
    teammate's, and `next` points at /roadmap:intake. With no roadmap of this installation's found, a roadmap of this
    checkout whose file names no owner and whose home is this checkout (`_unowned_here`) gets both ways on
    (`NEXT_NO_OWNER`): /roadmap:takeover if it is this person's, /roadmap:intake if it is a teammate's; no `next`."""
    mode = doctor.check_permission_mode()  # doctor's own reading: one definition of unattended
    brief: dict[str, Any] = {
        "where": "", "todo": [], "next": None, "board": {"url": None, "alive": False, "offer": False},
        "stale": [], "interrupted": False, "maybe_live": False, "resume": None, "home": None,
        "here": False, "unattended": mode["unattended"], "default_mode": mode["default_mode"], "go": False,
        # the standing go from the Log ({on, section, since, spoken}); `go` above means "may continue into the command"
        "standing_go": {"on": False, "section": None, "since": None, "spoken": False},
    }
    try:
        session = _root(cwd)
    except RoadmapError:
        brief["where"] = NEXT_NO_REPO
        brief["todo"] = ["Start Claude Code in your project's folder, then type /roadmap:next there."]
        return brief
    lost = _marked_teammates_roadmap(session)
    # never run, recreate or resume another's roadmap; one taken from this installation is not offered back
    if (lost is not None and Path(lost["home"]).is_dir() and moved_from_here(session, lost["slug"]) is None
            and not _takeover_unlanded(session, lost["slug"], lost["owner_id"])):
        brief["where"] = NEXT_LOST_ID.format(
            slug=lost["slug"], label=owner_name(lost["owner_id"], lost["owner_label"]), home=lost["home"],
        )
        return brief
    try:
        found: dict[str, Any] | None = None if lost is not None else locate_roadmap(session, slug)
    except RoadmapError as exc:
        if str(exc) != NO_ROADMAP:
            raise
        found = None
    home_created = False
    unowned = _unowned_here(session) if found is None else []
    if unowned:  # the first only: a takeover refuses a second roadmap while this installation runs one here
        folder = session.as_posix()
        brief["where"] = NEXT_NO_OWNER.format(slug=unowned[0], folder=folder)
        brief["todo"] = [line.format(slug=unowned[0], folder=folder) for line in NEXT_NO_OWNER_TODO]
    elif found is None:
        teammates = open_teammates(session)
        brief["where"] = NEXT_NONE_OF_YOURS.format(open="; ".join(
            f"{item['slug']} ({item['owner_label']}, {status_words(item['status'])})" for item in teammates
        )) if teammates else NEXT_NO_ROADMAP
        brief["next"] = {"command": "/roadmap:intake", "folder": session.as_posix()}
    elif found["status"] == "released" and not found["close_incomplete"]:
        brief["where"] = f"Roadmap {found['slug']} is closed. {NEXT_NO_ROADMAP}"
        brief["next"] = {"command": "/roadmap:intake", "folder": found["main_checkout"]}
    else:
        home, home_ok, home_created = found["home"], found["home_ok"], found["home_created"]
        brief["home"] = home
        done_folder = found["main_checkout"] if home_created or not home_ok else home
        if found["close_incomplete"]:
            brief["where"] = (f"Roadmap {found['slug']} is released but not closed: the close stopped"
                              " before it finished.")
            brief["next"] = {"command": "/roadmap:done", "folder": done_folder}
            brief["interrupted"] = True
            brief["resume"] = dict(brief["next"])
        elif not home_ok:
            trunk = gs.detect_trunk(session, gs.detect_main_branch(session))["trunk"] or "<trunk>"
            brief["where"] = (f"Roadmap {found['slug']} is {status_words(found['status'])}, but its home"
                              f" folder ({home}) is missing.")
            brief["todo"] = [
                f'Recreate home from the main checkout ({found["main_checkout"]}): git worktree add "{home}" {trunk}'
            ]
            if found["next_command"] not in ("none", ""):
                brief["next"] = {"command": found["next_command"], "folder": home}
        else:
            payload = gather_status(Path(home), found["slug"], [], use_gh=True)
            status = payload["status"]
            brief["where"] = _where_sentence(found["slug"], status, payload)
            brief["todo"] = _next_todo(payload, status, home)
            brief["standing_go"] = payload["standing_go"]
            command = payload["next_command"]
            if command == "/roadmap:setup":
                command = f"/roadmap:setup {found['slug']}"
            if command not in ("none", ""):
                brief["next"] = {"command": command, "folder": done_folder if command == "/roadmap:done" else home}
            url = payload["board_url"]
            alive = bool(url) and board_alive(url, found["slug"])
            brief["board"] = {"url": url, "alive": alive, "offer": not alive}
            brief["stale"] = [
                {"title": item["title"], "quiet_minutes": int(item["age_min"] or 0)}
                for item in payload["slices"] if "stale" in item["flags"]
            ]
            orphaned = [
                item for item in payload["slices"] if item["status"] == "building" and "orphaned" in item["flags"]
            ]
            if status in ("running", "tuning") and orphaned:
                state_file = find_state_file(Path(home), found["slug"])
                if all(_gone_quiet(item, state_file, payload["stale_after"]) for item in orphaned):
                    brief["interrupted"] = True
                    brief["resume"] = {"command": "/roadmap:run", "folder": home}
                else:
                    brief["maybe_live"] = True
                    brief["where"] += f" {NEXT_MAYBE_LIVE}"
                    brief["todo"].append(NEXT_MAYBE_LIVE_TODO.format(home=home))
                    brief["next"] = {"command": "/roadmap:status", "folder": home}
    nxt = brief["next"]
    if nxt is not None:
        brief["here"] = _here(session, nxt["command"], nxt["folder"], found["home"] if found else "", home_created)
        needs_unattended = nxt["command"].startswith("/roadmap:run")
        brief["go"] = brief["here"] and (brief["unattended"] or not needs_unattended) and not brief["maybe_live"]
    return brief


# --------------------------------------------------------------------------
# brief: the orchestrator's short resume, plain text (a start, a resume, each monitor expiry)
# --------------------------------------------------------------------------

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
BRIEF_TITLE_MAX = 32  # a slice title on its line
BRIEF_TEXT_MAX = 32  # any other free text: a question, a block, a gate's done-when, a mark's value
# each situation `brief_situation` names: the file (from the plugin's root) and the heading line, or the
# numbered step's start, to read for it
BRIEF_READS: dict[str, tuple[str, str]] = {
    "intake": ("references/run-start.md", "## 1. Where are we"),
    "setup": ("references/planning.md", "1. **Screens.**"),
    "planning": ("references/planning.md", "3. **Spawn planners.**"),
    "manifest": ("references/run-start.md", "## 2. Preflight, from the repo at this moment"),
    "tuning": ("references/run-start.md", "## 1. Where are we"),
    "other-session": ("references/run-start.md", "### 11.2 Resume"),
    "unknown-watcher": ("references/run-start.md", "### 11.2 Resume"),
    "resume": ("references/run-start.md", "### 11.2 Resume"),
    "loop": ("skills/run/SKILL.md", "## 9. The PM loop"),
    "wave-boundary": ("references/run-wave.md", "## 12. Compile (librarian)"),
    "tail": ("references/tail.md", "1. **Checks.**"),
    "merged": ("references/tail.md", "9. **Release stop.**"),
    "released": ("references/run-start.md", "## 1. Where are we"),
    "start": ("references/run-start.md", "## 1. Where are we"),
}
# the `next:` line's sentence per situation; `, read <file> <section>` follows it
BRIEF_NEXT: dict[str, str] = {
    "intake": "the roadmap is being scoped: say to finish /roadmap:intake first, and stop",
    "setup": "show the slice screens, then plan the slices",
    "planning": "pick up the plans that validate, then spawn the planners still needed",
    "manifest": "a first run: the approval record if one is asked, then preflight",
    "tuning": "a tune round: install the rules, then plan its slices",
    "other-session": "another session runs this roadmap (its watcher's pid above): start no lead, arm no watchdog,"
                     " and end the turn",
    "unknown-watcher": "a watcher's lease is live and whose it is cannot be told: at a monitor expiry of this session"
                       " it is this session's own, go on with the loop; on a start or a resume, follow the resume",
    "resume": 'no session watches this roadmap: resume each row by its flags from brief --live "", then arm the watchdog',
    "loop": "this session's watcher runs: probe the paused slices, sweep the cuts and the lost leads, and re-arm at"
            " each expiry",
    "wave-boundary": "the wave is merged: compile, then the wave boundary",
    "tail": "every slice is merged or parked: compile, then the tail (run §14 step 1 first)",
    "merged": "print the release stop (the text of kickoff next, word for word), and stop",
    "released": "the roadmap is closed: say so (or that /roadmap:done finishes the close, when locate says"
                " close_incomplete), and stop",
    "start": "an unknown status: follow the status line of §1",
}


def brief_situation(payload: dict[str, Any]) -> str:
    """The key of BRIEF_READS for this status payload: the header status, and while `running` what
    the watcher and the wave say (a live watcher not this session's first: `other-session` when it is
    another's, `unknown-watcher` when whose it is cannot be told)."""
    status = payload["status"]
    if status != "running":
        return status if status in STATUSES else "start"
    watcher = payload.get("watcher") or {}
    if watcher.get("live") and watcher.get("mine") is False:
        return "other-session"
    if watcher.get("live") and watcher.get("mine") is None:
        return "unknown-watcher"
    if payload.get("next_command") == "/roadmap:done":
        return "tail"
    if payload.get("wave_done") and int(payload.get("last_wave") or 1) > int(payload.get("wave") or 1):
        return "wave-boundary"
    return "loop" if watcher.get("live") else "resume"


def brief_section_label(heading: str) -> str:
    """`## 9. The PM loop` as `§9`, `### 11.2 Resume` as `§11.2`, `3. **Spawn planners.**` as `step 3 (Spawn planners)`."""
    match = re.match(r"#+ (\d+(?:\.\d+)*)\.? ", heading)
    if match:
        return f"§{match.group(1)}"
    match = re.match(r"(\d+)\. \*\*(.+?)\.?\*\*", heading)
    if match:
        return f"step {match.group(1)} ({match.group(2)})"
    return heading.lstrip("# ").strip()


def brief_reads(root: Path | None = None) -> dict[str, str]:
    """Each situation's `<absolute file, forward slashes> <section>`; the plugin's root is the parent of `scripts/`."""
    base = PLUGIN_ROOT if root is None else root
    return {key: f"{(base / file).as_posix()} {brief_section_label(heading)}" for key, (file, heading) in BRIEF_READS.items()}


def _brief_cut(text: Any, limit: int) -> str:
    """One line (every run of whitespace, line separators included, as one space), cut to `limit` characters."""
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= limit else flat[:limit - 3].rstrip() + "..."


def _brief_minutes_until(minute: str, clock: float) -> int | None:
    try:
        moment = datetime.strptime(minute, MINUTE_FORMAT).timestamp()
    except (ValueError, OverflowError, OSError):
        return None
    return max(0, math.ceil((moment - clock) / 60))


def merged_count(slices: list[dict[str, Any]]) -> tuple[int, int]:
    """(merged, total) of a status payload's slices: `brief`'s `merged=<m>/<t>` and the closing messages' "<m> of <t>
    merged". The total counts every slice, parked ones included (a parked slice is never merged)."""
    return sum(1 for item in slices if item["status"] == "merged"), len(slices)


def brief_text(payload: dict[str, Any], reads: dict[str, str], now: float | None = None) -> str:
    """`brief`'s text from one status payload (`gather_status` with the lease): one line each, in this
    order, a line with nothing to say left out; every free text cut per field. `reads` is `brief_reads()`. The first
    line counts the merged slices of all of them, the one count of slices no other line gives."""
    clock = time.time() if now is None else now
    merged, total = merged_count(payload["slices"])
    lines = [f"roadmap {payload['slug']} status={payload['status']} wave={payload['wave']} trunk={payload['trunk']}"
             f" merged={merged}/{total}"]
    go = payload.get("standing_go") or {}
    if go.get("on"):
        lines.append(f"go: on ({go.get('section')})")
    elif go.get("spoken"):
        lines.append("go: spoken")
    models = payload.get("models") or {}
    if models.get("top") is not None or models.get("builder") is not None:
        lines.append(f"models: top={models.get('top')} builder={models.get('builder')} source={models.get('source')}")
    for item in payload["slices"]:
        if item["status"] == "merged":
            continue
        parts = [item["id"], item["status"]]
        if item.get("flags"):
            parts.append(",".join(item["flags"]))
        if item.get("age_min") is not None:
            parts.append(f"age={item['age_min']}m")
        if item.get("pr_number"):
            parts.append(f"pr={item['pr_number']}")
        if item.get("launcher"):
            parts.append(f"launcher={item['launcher']}")
        cut = item.get("cut")
        if cut is not None and cut.get("state") == "resolving":
            parts.append("cut=resolving")
        parts.append(f'"{_brief_cut(item.get("title"), BRIEF_TITLE_MAX)}"')
        lines.append(" ".join(parts))
    agents: list[str] = []
    for entry in payload.get("agents", []):
        if entry.get("role") == "lead":  # a lead is on its slice's line
            continue
        bits = [entry["name"], f"attempt={entry.get('attempt')}"]
        if entry.get("age") is not None:
            bits.append(f"age={entry['age']}m")
        if entry.get("restarts"):
            bits.append(f"restarts={entry['restarts']}")
        if entry.get("lost"):
            bits.append("lost")
        if entry.get("wait_until"):
            bits.append(f"wait_until={entry['wait_until']}")
        agents.append(" ".join(bits))
    if agents:
        lines.append("agents: " + "; ".join(agents))
    paused: list[str] = []
    for entry in payload.get("paused", []):
        bits = [entry["id"], entry["cause"]]
        retry = _brief_minutes_until(entry["retry_after"], clock) if entry.get("retry_after") else None
        if retry is not None:
            bits.append(f"retry={retry}m")
        bits.append(f"due={'true' if entry.get('due') else 'false'}")
        paused.append(" ".join(bits))
    if paused:
        lines.append("paused: " + "; ".join(paused))
    waiting = [f"{g['id']} gate: {_brief_cut(g.get('done_when'), BRIEF_TEXT_MAX)}" for g in payload.get("waiting_on_user", [])]
    for item in payload["slices"]:
        if item["status"] != "blocked":
            continue
        cut = item.get("cut")
        if cut is None:
            waiting.append(f"{item['id']} blocked: {_brief_cut(item.get('blocked'), BRIEF_TEXT_MAX)}")
        elif cut.get("state") == "question":
            waiting.append(f"{item['id']} cut answered: apply it" if cut.get("answer")
                           else f"{item['id']} cut question: {_brief_cut(cut.get('question'), BRIEF_TEXT_MAX)}")
    if waiting:
        lines.append("waiting: " + "; ".join(waiting))
    watcher = payload.get("watcher")
    if watcher is not None:
        if watcher.get("live"):
            gh = watcher.get("gh")
            whose = {True: "mine", False: "other"}.get(watcher.get("mine"), "unknown")
            lines.append(f"watcher: runs {whose}"
                         f" gh={'unknown' if gh is None else str(bool(gh)).lower()} pid={watcher.get('pid')}")
        else:
            lines.append("watcher: none")
    limit = payload.get("limit_back")
    if limit:
        lines.append(f"limit: back {limit['minutes']}m ago")
    marks = payload.get("marks") or {}
    if marks:
        lines.append("marks: " + "; ".join(f"{name}={_brief_cut(value, BRIEF_TEXT_MAX)}" for name, value in marks.items()))
    situation = brief_situation(payload)
    lines.append(f"next: {BRIEF_NEXT[situation]}, read {reads[situation]}")
    return "\n".join(lines) + "\n"


def brief_of(cwd: Path, slug: str | None, use_gh: bool = True, live_ids: list[str] | None = None) -> str:
    """`brief`: from home only (`require_home`), one `gather_status` with the watcher's lease, so at most
    one process list; a slice's flags are those of a plain `status`, or of `status --live` with
    `live_ids` (`orphaned`, `lead-lost`)."""
    root = _root(cwd)
    require_home(load_state(root, slug), root)
    return brief_text(gather_status(root, slug, live_ids, use_gh=use_gh, with_lease=True), brief_reads())


def write_utf8(text: str) -> int:
    """Plain text as UTF-8 bytes, whatever the console's code page; 0, the exit status."""
    sys.stdout.flush()
    sys.stdout.buffer.write(text.encode("utf-8"))
    sys.stdout.buffer.flush()
    return 0


# --------------------------------------------------------------------------
# the user's instruction file: docs/roadmap/<slug>.you.md, generated only
# --------------------------------------------------------------------------

# written as numbered imperative steps, one meaning per word; the prompt is the closing messages' own
# (`MESSAGE_PASTE_YOU`), and the part for the session (`YOU_SESSION`) holds what that prompt leaves out
YOU_TEMPLATE = """\
```text
$prompt
```

# Roadmap $slug: your tasks

`roadmap_state.py you render` writes this file. Do not edit it. The next render replaces it.
To work through it, paste the block above into a Claude session.

## For the Claude session that reads this file

$session

## Waiting on you

$waiting
## Done

$done
"""
# the guided session is an ordinary session: it runs the state tool in full (`state_command`), never a slash command
YOU_SESSION = """\
Run each command below through Bash, as written. `<id>` is the task's id.

1. Work through the tasks under "Do now", one at a time, in their order.
2. For each task, say what to do and why. Verify its check where that is possible. Never print a secret.
3. When a task is done, tick it, commit the tick and push it, in place of its `Then type` line:
   `cd "$home" && $state tick <id> && git add docs/roadmap && git commit -m "Update roadmap $slug" && $state trunk push`
4. Never run a slash command: this session cannot run one.
5. After each tick, read this file again: the tick replaced it.
6. When nothing is left under "Do now", run this command and print the `text` of its output word for word.
   Then stop.
   `cd "$home" && $state kickoff next`
7. If a command of step 3 or 6 fails, show its error, tell the user to type `/roadmap:next` in `$home`, and stop.
   A task whose check does not pass stays open: tell the user what did not pass, and do not tick it."""
# a render that does not know roadmap's data folder: every state command needs it (`require_home` reads the
# installation id there), so the file gives none
YOU_SESSION_NO_DATA = """\
1. Work through the tasks under "Do now", one at a time, in their order.
2. For each task, say what to do and why. Verify its check where that is possible. Never print a secret.
3. This file gives no state command: its render did not know roadmap's data folder. When a task is done,
   tell the user to type its `Then type` line.
4. When nothing is left under "Do now", tell the user to type `/roadmap:next` in `$home`, and stop."""
# a `release` check under "At the review": no tick line, the close confirms it
YOU_REVIEW_CONFIRM = "`/roadmap:done` asks about it, and its go confirms it."
YOU_NOTHING = "Nothing waits on you."
YOU_NOTHING_NOW = "Nothing to do now. Each task under Later says what it waits for."
YOU_NOTHING_NOW_REVIEW = "Nothing to do now."
YOU_NONE_DONE = "No task is done yet."
YOU_TICK_LOG_RE = re.compile(r"^- (\d{4}-\d{2}-\d{2}) \d{2}:\d{2} gate (\S+) ticked")


def you_path(root: Path, slug: str) -> Path:
    return root / STATE_DIR / f"{slug}{YOU_SUFFIX}"


def _you_steps(gate: dict[str, str], state: State) -> list[str]:
    """The gate's kickoff text split on ';', else its done-when restated as steps."""
    kickoff = [part.strip().rstrip(".") + "." for part in gate.get("kickoff", "").split(";") if part.strip()]
    if kickoff:
        return kickoff
    done_when = gate["done-when"].strip()
    env = ENV_GATE_RE.match(done_when)
    if env:
        source = state.header["setup-env-source"] or ".env"
        return [
            f"Open `{source}` in `{state.header['home']}` in your editor.",
            f"Add the line `{env.group(1)}=<the value>`. Type the value in the file only, never in a chat.",
            "Save the file.",
        ]
    return [f"Make this true: {done_when.rstrip('.')}." if done_when else "Do the task the title names."]


def _you_steps_restate(gate: dict[str, str]) -> bool:
    """The steps `_you_steps` gives are only the done-when restated (no kickoff text, no env-key
    steps): the `Check:` line would say the same sentence a second time."""
    done_when = gate["done-when"].strip()
    return bool(done_when) and not gate.get("kickoff", "").strip() and not ENV_GATE_RE.match(done_when)


def _you_cut_entry(number: int, item: dict[str, str], cut: dict[str, str]) -> str:
    """A cut question as a `Do now` entry: the words of the `next` brief's to-do."""
    ident = item["id"]
    return "\n".join([
        f"{number}. {item['title']} needs your answer on a merge conflict at its cut",
        f"   - Question: {cut['question']}",
        f"   - Recommended: {cut['recommended']}",
        f"   - Reply `cut {ident} yes` to do that.",
        f"   - Reply `cut {ident} done` once you resolved it yourself.",
        f"   - Reply `cut {ident} <what to do instead>` to do something else"
        f" (in a fresh session: /roadmap:run cut {ident} <reply>).",
    ])


# a repo-relative path inside a gate's text: punctuation around it stays outside the path
YOU_PATH_LEAD = "([{<\"'`"
YOU_PATH_TRAIL = ".,;:!?)]}>\"'`"
# not a relative path: absolute (drive, /, \, ~), a URL, or a glob, placeholder or markup inside
YOU_PATH_SKIP_RE = re.compile(r"^(?:[A-Za-z]:|[/\\~])|://|[*?<>|$\[\](){}`\"'#]")
YOU_PATH_EXT_RE = re.compile(r"\.(?=[0-9]*[A-Za-z])[A-Za-z0-9]{1,10}$")
YOU_PATH_PREFIX_SEPARATORS = ("_", "-", ".")


def _you_base(state: State, root: Path) -> Path:
    """Where a gate's relative paths resolve: home only. A file a slice writes reaches home with
    its merge, and the gate's `ready-when` names that slice, so the path exists exactly when the
    task is ready; a worktree path is never written into the file."""
    home = state.header["home"]
    return Path(home) if home and Path(home).is_dir() else root


def _you_find(base: Path, rel: str) -> str | None:
    """`base/rel` when it exists, else the one entry of its folder named `rel`'s last part plus
    a suffix (`migrations/0003` names `migrations/0003_add_orders.sql`); None otherwise."""
    if (base / rel).exists():
        return f"{base.as_posix()}/{rel}"
    parent, _, name = rel.rstrip("/").rpartition("/")
    folder = base / parent if parent else base
    if not name or not folder.is_dir():
        return None
    try:
        matches = [
            entry.name for entry in folder.iterdir()
            if entry.name.startswith(name) and entry.name[len(name):len(name) + 1] in YOU_PATH_PREFIX_SEPARATORS
        ]
    except OSError:
        return None
    if len(matches) != 1:
        return None
    return f"{base.as_posix()}/{parent + '/' if parent else ''}{matches[0]}"


def _you_absolute_paths(text: str, base: Path) -> str:
    """Each repo-relative path token in `text` written as an absolute forward-slash path under
    `base` (home), so the editor opens it on a click. A token is a path when it holds a `/`, is
    not absolute or a URL, and has a file extension or resolves under `base`."""

    def swap(match: re.Match[str]) -> str:
        token = match.group(0)
        lead = len(token) - len(token.lstrip(YOU_PATH_LEAD))
        rel = token[lead:].rstrip(YOU_PATH_TRAIL)
        if "/" not in rel or YOU_PATH_SKIP_RE.search(rel):
            return token
        found = _you_find(base, rel)
        if found is None:
            if not YOU_PATH_EXT_RE.search(rel.rstrip("/").rpartition("/")[2]):
                return token
            found = f"{base.as_posix()}/{rel}"
        return token[:lead] + found + token[lead + len(rel):]

    return re.sub(r"\S+", swap, text)


def _you_trunks(root: Path) -> tuple[str, str]:
    try:
        main_branch = gs.detect_main_branch(root) or "main"
        return gs.detect_trunk(root, main_branch)["trunk"] or main_branch, main_branch
    except (gs.GitStateError, OSError, KeyError):
        return "main", "main"


def you_session(state: State) -> str:
    """The task file's part for the session that reads it: the tick, its commit and push as `/roadmap:status tick`
    makes them, and `kickoff next` once "Do now" is empty, each a full command (`state_command`: this interpreter,
    this script, the data folder) run from home. A render that does not know the data folder gives no command."""
    try:
        command = state_command()
    except (RoadmapError, OSError):
        return Template(YOU_SESSION_NO_DATA).substitute(home=state.header["home"])
    return Template(YOU_SESSION).substitute(home=state.header["home"], state=command, slug=state.slug)


def render_you(state: State, root: Path, merged_ids: set[str] | None = None) -> str:
    """The instruction file's text: the paste-prompt (`MESSAGE_PASTE_YOU`, the closing messages' own), the part for
    the session that reads it (`you_session`), the open user gates under `Do now` (ready) and `Later` (waiting, each
    saying what for), each group in the order the slices they hold dispatch, then the open `release` checks under
    `At the review` (the close confirms them: no tick line), and every ticked gate. `merged_ids` are the merged
    slices (`local_merged_ids` when omitted)."""
    home = state.header["home"]
    rank = {sid: n for n, sid in enumerate(_dependency_order(state))}
    titles = {row["id"]: row["title"] for row in state.slices}
    open_gates = [g for g in state.gates if g["ticked"] != "yes" and g["owner"] == "user"]
    open_gates.sort(key=lambda g: min((rank.get(sid, len(rank)) for sid in gate_blocks(g)), default=len(rank) + 1))
    readiness = gate_states(state, local_merged_ids(state, root) if merged_ids is None else merged_ids)
    # a `release` check is message 2's, never a task of Do now: `/roadmap:done`'s go confirms it
    review = [g for g in open_gates if g["kind"] == "release"]
    now = [g for g in open_gates if g["kind"] != "release" and readiness[g["id"]][0] == "ready"]
    later = [g for g in open_gates if g["kind"] != "release" and readiness[g["id"]][0] == "waiting"]
    base = _you_base(state, root)
    links = look_at_links(state)
    # a cut question waits for the owner; a cut an agent is resolving waits for nobody
    cuts = [
        (row, cut) for row in state.slices
        if (cut := cut_of(row["blocked"])) is not None and cut["state"] == "question"
    ]

    def task(number: int, gate: dict[str, str]) -> str:
        held = [titles.get(sid, sid) for sid in gate_blocks(gate)]
        lines = [f"{number}. {gate['title']}"]
        look = look_at_text(gate, links.get(gate["id"], ""), readiness[gate["id"]][0],
                            look_at_home(state, gate, base.as_posix()))
        if look:
            lines.append(f"   - Look at: {look}")
        lines.append(f"   - Holds: {', '.join(held) if held else 'no slice'}.")
        if readiness[gate["id"]][0] == "waiting":
            after = parse_ready_when(gate.get("ready-when", ""))[0] == "released"
            lines.append(f"   - Waits for: {readiness[gate['id']][1]}. "
                         + ("Do it after `/roadmap:done`." if after else "Do it once that is in."))
        lines.append("   - Do this:")
        lines += [
            f"     {step}. {_you_absolute_paths(text, base)}"
            for step, text in enumerate(_you_steps(gate, state), start=1)
        ]
        if not _you_steps_restate(gate):
            lines.append(f"   - Check: {_you_absolute_paths(gate['done-when'], base) or 'no check given'}")
        lines += [
            f"   - Then type, from `{home}`: `/roadmap:status tick {gate['id']}`",
            f"   - When `/roadmap:run` waits in your terminal, type `done {gate['id']}` there instead.",
        ]
        return "\n".join(lines)

    def check(number: int, gate: dict[str, str]) -> str:
        lines = [f"{number}. {gate['title']}"]
        look = look_at_text(gate, links.get(gate["id"], ""), readiness[gate["id"]][0],
                            look_at_home(state, gate, base.as_posix()))
        if look:
            lines.append(f"   - Look at: {look}")
        lines += [f"   - Check: {_you_absolute_paths(gate['done-when'], base) or 'no check given'}",
                  f"   - {YOU_REVIEW_CONFIRM}"]
        return "\n".join(lines)

    # one numbering across the groups: Later continues where Do now stops, At the review where Later stops
    groups: list[str] = []
    if open_gates or cuts:
        do_now = [_you_cut_entry(n, row, cut) for n, (row, cut) in enumerate(cuts, start=1)]
        do_now += [task(n, g) for n, g in enumerate(now, start=len(cuts) + 1)]
        nothing = YOU_NOTHING_NOW if later else YOU_NOTHING_NOW_REVIEW
        groups.append("### Do now\n\n" + ("\n\n".join(do_now) if do_now else nothing))
        if later:
            groups.append(
                "### Later\n\n"
                + "\n\n".join(task(n, g) for n, g in enumerate(later, start=len(cuts) + len(now) + 1))
            )
        if review:
            first = len(cuts) + len(now) + len(later) + 1
            groups.append("### At the review\n\n" + "\n\n".join(check(n, g) for n, g in enumerate(review, start=first)))
    tasks = groups
    ticked_on: dict[str, str] = {}
    for line in state.sections.get("Log", "").splitlines():
        match = YOU_TICK_LOG_RE.match(line)
        if match:
            ticked_on[match.group(2)] = match.group(1)
    done = [
        f"- [x] {g['title']} (ticked {ticked_on.get(g['id'], 'on an unknown date')})"
        for g in state.gates if g["ticked"] == "yes"
    ]
    text = Template(YOU_TEMPLATE).substitute(
        prompt=MESSAGE_PASTE_YOU.format(you=you_path(root, state.slug).resolve().as_posix()), slug=state.slug,
        session=you_session(state), waiting="\n\n".join(tasks) + "\n" if tasks else YOU_NOTHING + "\n",
        done="\n".join(done) if done else YOU_NONE_DONE,
    )
    return re.sub(r"\n{3,}", "\n\n", text)


def you_write(state: State, root: Path, merged_ids: set[str] | None = None) -> Path:
    """Regenerate the instruction file. At `released` a file the close already deleted is never
    written again, so no later call brings it back into the `Close roadmap` commit; one still
    on disk (a close that stopped before its delete) is kept current until the delete."""
    path = you_path(root, state.slug)
    if state.header["status"] == "released" and not path.is_file():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_text(path, render_you(state, root, merged_ids), "\n")
    return path


def you_delete(root: Path, slug: str) -> bool:
    path = you_path(root, slug)
    if not path.is_file():
        return False
    path.unlink()
    return True


# --------------------------------------------------------------------------
# TODOS.md: each slice's line carries a marker so done can tick it
# --------------------------------------------------------------------------

TODO_OPEN_RE = re.compile(r"^(\s*[-*] )\[ \] ")
TODO_SECTION_END_RE = re.compile(r"^#{1,2} ")


def todo_marker(slug: str, slice_id: str) -> str:
    return f"(roadmap {slug}: {slice_id})"


def todo_add(text: str, slug: str, items: list[dict[str, Any]]) -> tuple[str, dict[str, list[str]]]:
    """Per triage slice item: `todo_new` appends a marked line under `## Roadmap <slug>` (the
    heading is created at the end when absent); `todo_match` marks the first unticked item
    whose text equals it. An item whose marker is already in the file is left alone."""
    lines = text.splitlines()
    result: dict[str, list[str]] = {"added": [], "marked": [], "unmatched": []}
    heading = f"## Roadmap {slug}"
    for item in items:
        marker = todo_marker(slug, item["id"])
        if any(marker in line for line in lines):
            continue
        if item.get("todo_new"):
            entry = f"- [ ] {item['title']} {marker}"
            start = next((i for i, line in enumerate(lines) if line.strip() == heading), None)
            if start is None:
                if lines and lines[-1].strip():
                    lines.append("")
                lines.extend([heading, entry])
            else:
                end = next((j for j in range(start + 1, len(lines)) if TODO_SECTION_END_RE.match(lines[j])), len(lines))
                at = max((j + 1 for j in range(start + 1, end) if lines[j].strip()), default=start + 1)
                lines.insert(at, entry)
            result["added"].append(item["id"])
        elif item.get("todo_match"):
            hit = next((
                i for i, line in enumerate(lines)
                if (m := TODO_RE.match(line)) and m.group(1) == " " and m.group(2) == item["todo_match"]
            ), None)
            if hit is None:
                result["unmatched"].append(item["id"])
            else:
                lines[hit] = f"{lines[hit].rstrip()} {marker}"
                result["marked"].append(item["id"])
    if not result["added"] and not result["marked"]:
        return text, result
    return "\n".join(lines) + "\n", result


def todo_tick(text: str, slug: str, slice_id: str) -> tuple[str, list[int]]:
    """Tick every unticked line carrying the slice's marker; returns their 1-based numbers."""
    marker = todo_marker(slug, slice_id)
    lines = text.splitlines()
    ticked: list[int] = []
    for index, line in enumerate(lines):
        match = TODO_OPEN_RE.match(line)
        if match and marker in line:
            lines[index] = f"{match.group(1)}[x] {line[match.end():]}"
            ticked.append(index + 1)
    if not ticked:
        return text, ticked
    return "\n".join(lines) + "\n", ticked


# `todo sync`: the follow-up section (the tasks done after the release) and the later section (what leads
# reported as left over), each line marked like a slice's so a second run finds it
TODO_PARTS: tuple[str, ...] = ("follow-up", "later")
LATER_SOURCE_RUN = "run"


def todo_heading(slug: str, part: str) -> str:
    """`## Roadmap <slug>: follow-up` or `## Roadmap <slug>: later`. The colon keeps either from being
    `## Roadmap <slug>` of `todo_add`, or that heading of another slug."""
    return f"## Roadmap {slug}: {part}"


def follow_up_items(state: State) -> list[dict[str, Any]]:
    """Every `advisory` gate that waits for `status:released`, ticked or not, in the Gates section's order:
    its id, title, tick, and the lines indented under it. The steps are the task file's (`_you_steps`, the
    env-key steps naming home included), but a relative path stays relative: the task file makes it absolute
    under home, which the close may remove, and `TODOS.md` stands at the repo's root. A step that starts `When:`
    comes first, then `Do this:` with the other steps numbered, then `Done when:`. Steps that only
    restate the done-when (`_you_steps_restate`) are left out, so only the done-when line stands."""
    items: list[dict[str, Any]] = []
    for gate in state.gates:
        if gate["kind"] != "advisory" or parse_ready_when(gate["ready-when"])[0] != "released":
            continue
        steps = [] if _you_steps_restate(gate) else _you_steps(gate, state)
        body = [f"  - {step}" for step in steps if step.startswith("When:")]
        rest = [step for step in steps if not step.startswith("When:")]
        if rest:
            body.append("  - Do this:")
            body += [f"    {number}. {step}" for number, step in enumerate(rest, start=1)]
        if gate["done-when"].strip():
            body.append(f"  - Done when: {gate['done-when'].strip()}")
        items.append({"id": gate["id"], "title": gate["title"], "ticked": gate["ticked"] == "yes", "body": body})
    return items


def parse_later_items(text: str, state: State) -> list[dict[str, Any]]:
    """The later items of a `--later-from` file: one per line, `<source>: <text>`, where `<source>` is a
    slice id of this roadmap or the word `run` (a slice named `run` gives the same ids). Blank lines are
    skipped. Each item's id is `later-<source>-<n>`, `<n>` counting that source's items in file order from
    1; from tune round r on, `later-<source>-r<r>-<n>`, so a later round never reuses a first round's id.
    Any line of another shape, an unknown source, an empty text, or an id that is a slice's or a gate's
    (`todo tick` would take it for that slice) refuses the whole list, the line named."""
    slice_ids = {row["id"] for row in state.slices}
    taken = slice_ids | {gate["id"] for gate in state.gates}
    rounds = int(state.header.get("tune-round") or "0")
    counts: dict[str, int] = {}
    items: list[dict[str, Any]] = []
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        source, sep, rest = line.partition(": ")
        where = f"--later-from line {number}"
        if not sep or not source or source != source.strip():
            raise RoadmapError(f"{where} is not `<source>: <text>`: {line!r}")
        if source != LATER_SOURCE_RUN and source not in slice_ids:
            raise RoadmapError(f"{where}: {source!r} is not a slice id of this roadmap nor `run`: {line!r}")
        if not rest.strip():
            raise RoadmapError(f"{where} has an empty text: {line!r}")
        counts[source] = counts.get(source, 0) + 1
        ident = f"later-{source}-{f'r{rounds}-' if rounds else ''}{counts[source]}"
        if ident in taken:
            raise RoadmapError(f"{where}: its id {ident} is the id of a slice or gate of this roadmap: {line!r}")
        items.append({"id": ident, "title": rest.strip(), "ticked": False, "body": []})
    return items


def _todo_indent(line: str) -> int:
    return len(line) - len(line.lstrip(" \t"))


def todo_sync(
    text: str, slug: str, follow_up: list[dict[str, Any]], later: list[dict[str, Any]] | None,
) -> tuple[str, dict[str, list[str]]]:
    """Bring the follow-up and later sections of a TODOS text up to date. An item is a marked line
    `- [ ] <title> (roadmap <slug>: <id>)` with its body indented under it; the lines under it are those
    directly after it, each non-blank and indented deeper than the item's line. An item whose marker
    stands anywhere in the text keeps its line and its place: a follow-up item is ticked when its task is
    (never unticked) and gets its body rewritten when it differs; a later item is left as it is. A new
    item goes last in its section. A section's heading is written with its first item, after
    `## Roadmap <slug>` (the later one after the follow-up one) when that stands, else at the end. No
    other line is touched. `later` None leaves the later section alone. Returns the text, the same object
    when nothing changed, and the ids `added`, `changed` and `kept`."""
    lines = text.splitlines()
    result: dict[str, list[str]] = {"added": [], "changed": [], "kept": []}
    for part, items in (("follow-up", follow_up), ("later", later or [])):
        heading = todo_heading(slug, part)
        for item in items:
            marker = todo_marker(slug, item["id"])
            at = next((i for i, line in enumerate(lines) if marker in line), None)
            if at is not None:
                if part == "later" or not TODO_RE.match(lines[at]):
                    result["kept"].append(item["id"])
                    continue
                indent = _todo_indent(lines[at])
                end = at + 1
                while end < len(lines) and lines[end].strip() and _todo_indent(lines[end]) > indent:
                    end += 1
                body = [lines[at][:indent] + line for line in item["body"]]
                opened = TODO_OPEN_RE.match(lines[at])
                if (not item["ticked"] or not opened) and lines[at + 1:end] == body:
                    result["kept"].append(item["id"])
                    continue
                if item["ticked"] and opened:
                    lines[at] = f"{opened.group(1)}[x] {lines[at][opened.end():]}"
                lines[at + 1:end] = body
                result["changed"].append(item["id"])
                continue
            entry = [f"- [ ] {item['title']} {marker}", *item["body"]]
            if item["ticked"]:
                entry[0] = f"- [x] {item['title']} {marker}"
            start = next((i for i, line in enumerate(lines) if line.strip() == heading), None)
            if start is None:
                anchors = [f"## Roadmap {slug}", *([todo_heading(slug, "follow-up")] if part == "later" else [])]
                anchor = max((i for i, line in enumerate(lines) if line.strip() in anchors), default=None)
                entry = [heading, *entry]
                if anchor is None:
                    if lines and lines[-1].strip():
                        lines.append("")
                    lines.extend(entry)
                    result["added"].append(item["id"])
                    continue
                start = anchor
                entry = ["", *entry]
            end = next((j for j in range(start + 1, len(lines)) if TODO_SECTION_END_RE.match(lines[j])), len(lines))
            at = max((j + 1 for j in range(start + 1, end) if lines[j].strip()), default=start + 1)
            if at < len(lines) and lines[at].strip():  # the next heading: one blank line before it
                entry.append("")
            lines[at:at] = entry
            result["added"].append(item["id"])
    if not result["added"] and not result["changed"]:
        return text, result
    return "\n".join(lines) + "\n", result


# --------------------------------------------------------------------------
# probe (Phase 0)
# --------------------------------------------------------------------------

ENV_TEMPLATES: tuple[str, ...] = (".env.example", ".env.template", ".env.sample")
TODO_RE = re.compile(r"^\s*[-*] \[( |x|X)\] (.+?)\s*$")
REPO_HINT_RE = re.compile(r"\brepo\b|github\.com/|\b[\w.-]+/[\w.-]+\)", re.IGNORECASE)


def read_todo_items(text: str) -> list[dict[str, Any]]:
    """Every checkbox line of a TODOS file, with its 1-based line number."""
    items: list[dict[str, Any]] = []
    for number, line in enumerate(text.splitlines(), start=1):
        match = TODO_RE.match(line)
        if match:
            items.append({"line": number, "text": match.group(2), "done": match.group(1).lower() == "x"})
    return items


def other_repo_mentions(text: str) -> list[str]:
    """Open todo items that name another repo: candidates for an other-repo gate."""
    return [item["text"] for item in read_todo_items(text) if not item["done"] and REPO_HINT_RE.search(item["text"])]


def detect_commands(root: Path) -> dict[str, str]:
    """Best-effort install and check commands; empty strings when unknown."""
    if (root / "package.json").is_file():
        try:
            scripts = json.loads((root / "package.json").read_text(encoding="utf-8")).get("scripts", {})
        except (json.JSONDecodeError, OSError):
            scripts = {}
        return {"install": "npm ci", "checks": "npm test" if "test" in scripts else ""}
    if (root / "pyproject.toml").is_file():
        return {"install": "pip install -e .", "checks": "python -m pytest -q"}
    if (root / "requirements.txt").is_file():
        return {"install": "pip install -r requirements.txt", "checks": "python -m pytest -q"}
    return {"install": "", "checks": ""}


DEPLOY_FILES: tuple[str, ...] = ("vercel.json", "netlify.toml", "fly.toml", "Procfile")


def deploy_signals(root: Path) -> list[str]:
    """What says main is a live product: a host's config file, a workflow that deploys, or an
    env-template key `PUBLIC_URL` or `*_URL` (named `<template> <KEY>`)."""
    signals = [name for name in DEPLOY_FILES if (root / name).is_file()]
    workflows = root / ".github" / "workflows"
    if workflows.is_dir():
        for path in sorted([*workflows.glob("*.yml"), *workflows.glob("*.yaml")]):
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if "deploy" in text.lower():
                signals.append(f".github/workflows/{path.name}")
    template = env_template_keys(root)
    signals += [f"{template['path']} {key}" for key in template["keys"] if key == "PUBLIC_URL" or key.endswith("_URL")]
    return signals


def _branch_ref(root: Path, name: str) -> str | None:
    """`refs/heads/<name>`, else `refs/remotes/origin/<name>`: never a bare name, which a tag
    of the same name would answer."""
    for ref in (f"refs/heads/{name}", f"refs/remotes/origin/{name}"):
        if gs._ref_exists(ref, root):
            return ref
    return None


def trunk_recommendation(
    root: Path, trunk_info: dict[str, Any], main_branch: str, signals: list[str]
) -> dict[str, str]:
    """The trunk intake recommends: a configured one stands; a deploy signal means `dev`; with
    neither and no dev branch, still `dev`, since a hosting service can deploy main from GitHub
    with no file in the repository; with a dev branch, `dev` only when it is already ahead of main."""
    if trunk_info["configured"]:
        return {"trunk": trunk_info["trunk"], "reason": "configured"}
    if signals:
        return {"trunk": "dev", "reason": f"{main_branch} deploys the live site ({', '.join(signals)})"}
    dev_ref = _branch_ref(root, "dev")
    if dev_ref is None:
        return {"trunk": "dev", "reason": f"no deploy file was found, but {main_branch} may still deploy; on a dev"
                                          f" trunk nothing reaches {main_branch} until /roadmap:done asks"}
    main_ref = _branch_ref(root, main_branch)
    ahead = gs._git_out(["rev-list", "--count", f"{main_ref}..{dev_ref}"], root) if main_ref else None
    count = int(ahead) if ahead and ahead.isdigit() else 0
    if count:
        return {"trunk": "dev", "reason": f"no deploy signal; dev is {count} commits ahead of {main_branch}"}
    return {"trunk": main_branch, "reason": f"no deploy signal; dev is not ahead of {main_branch}"}


def env_template_keys(root: Path) -> dict[str, Any]:
    """Keys of the first env template found; never reads the real .env."""
    for name in ENV_TEMPLATES:
        path = root / name
        if path.is_file():
            keys = []
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("export "):
                    line = line[len("export "):]
                key = line.split("=", 1)[0].strip()
                if key:
                    keys.append(key)
            return {"path": name, "keys": keys}
    return {"path": "", "keys": []}


def _settings_default_mode() -> str:
    return settings.default_mode()


# origin on github.com: https://, ssh:// or scp-like git@github.com:owner/repo, any user, any port
GITHUB_URL_RE = re.compile(r"^(?:[a-z][a-z0-9+.-]*://)?(?:[^@/\s]+@)?(?:www\.|ssh\.)?github\.com(?::\d+)?[:/]",
                           re.IGNORECASE)
# the host of an SSH remote: ssh://[user@]host[:port]/path, or scp-like [user@]host:path
SSH_URL_RE = re.compile(r"^(?:(?:git\+)?ssh://(?:[^@/\s]+@)?(?P<url_host>[^/:\s]+)(?::\d+)?/"
                        r"|(?:[^@/:\s]+@)?(?P<scp_host>[^/:\s]+):(?!//))", re.IGNORECASE)
SSH_HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")  # never an option, never a shell word
GITHUB_SSH_HOSTS = ("github.com", "ssh.github.com")
SSH_CONFIG_TIMEOUT_S = 5


def ssh_hostname(alias: str) -> str | None:
    """The host an SSH alias resolves to, from `ssh -G <alias>` (which reads the SSH config
    and connects to nothing); None when ssh is missing, fails or says nothing."""
    exe = shutil.which("ssh")
    if exe is None or not SSH_HOST_RE.match(alias):
        return None
    try:
        proc = subprocess.run([exe, "-G", alias], capture_output=True, encoding="utf-8", errors="replace",
                              stdin=subprocess.DEVNULL, timeout=SSH_CONFIG_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    for line in (proc.stdout or "").splitlines():
        key, _, value = line.strip().partition(" ")
        if key.lower() == "hostname" and value.strip():
            return value.strip().lower()
    return None


def github_url(url: str) -> bool:
    """A github.com URL, or an SSH remote whose host is an alias (`git@github-work:me/repo.git`)
    that the SSH config resolves to github.com."""
    url = url.strip()
    if GITHUB_URL_RE.match(url):
        return True
    match = SSH_URL_RE.match(url)
    if match is None:
        return False
    return ssh_hostname(match.group("url_host") or match.group("scp_host")) in GITHUB_SSH_HOSTS


def github_remote(root: Path) -> bool:
    """`origin` is a github.com URL (after git's own insteadOf rewriting, and through an SSH
    host alias)."""
    url = gs._git_out(["remote", "get-url", "origin"], root)
    return bool(url) and github_url(url)


def _todo_label(todo_path: Path | None, root: Path) -> str:
    if not todo_path or not todo_path.is_file():
        return ""
    try:
        return todo_path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return todo_path.as_posix()


def gather_probe(root: Path, todo: Path | None) -> dict[str, Any]:
    """Repo facts /roadmap:setup needs before any state file exists."""
    if todo is not None and not todo.is_file():
        raise RoadmapError(f"todo file not found: {todo.as_posix()}")
    main_branch = gs.detect_main_branch(root)
    trunk_info = gs.detect_trunk(root, main_branch)
    trunk = trunk_info["trunk"]
    fetch_origin(root)
    trunk_ref = gs.resolve_trunk_ref(trunk, root)
    main_ref = gs.resolve_main_ref(main_branch, root)
    ahead = behind = 0
    if trunk_ref and main_ref and trunk != main_branch:
        behind, ahead = gs._left_right(["rev-list", "--left-right", "--count", f"{main_ref}...{trunk_ref}"], root)
    worktrees = gs.parse_worktrees(gs._git_out(["worktree", "list", "--porcelain"], root) or "")
    checked_out_in = next(
        (wt["path"] for wt in worktrees if wt.get("branch") == trunk and not gs._same_path(Path(wt["path"]), root)),
        None,
    )
    repo_name = _main_repo_name(root)
    folder_problem = repo_folder_problem(worktrees_dir() / repo_name)
    home_path = (
        root.resolve() if trunk == main_branch
        else worktrees_dir() / repo_name / trunk_folder_name(trunk)
    )
    todo_path = todo if todo is not None else (root / "TODOS.md" if (root / "TODOS.md").is_file() else None)
    todo_text = todo_path.read_text(encoding="utf-8", errors="replace") if todo_path else ""
    # placeholder slug/home: probe can only judge the (permanent) lines before a slug exists,
    # so the SKILL reads permanent_ok and ignores the run-specific drift
    claude_text, _ = _read_claude_md(root / "CLAUDE.md")
    roadmaps = [p.stem for p in state_files(root / STATE_DIR)]
    branches = gs._git_out(["branch", "--list", "feature/*", "--format=%(refname:lstrip=2)"], root) or ""
    signals = deploy_signals(root)
    return {
        "root": root.as_posix(), "main_branch": main_branch, "trunk": trunk,
        "trunk_configured": trunk_info["configured"], "trunk_missing": trunk_info["missing"],
        "trunk_candidates": trunk_info["candidates"],
        "trunk_ahead_of_main": ahead, "main_ahead_of_trunk": behind,
        "trunk_checked_out_in": checked_out_in,
        "home_exists": home_path.is_dir(), "home_path": home_path.as_posix(),
        "worktree_folder_problem": folder_problem,
        "rules": rules_check(claude_text, "<slug>", "<home>"),
        "worktrees": [{"path": wt["path"], "branch": wt.get("branch")} for wt in worktrees[1:]],
        "feature_branches": [line.strip() for line in branches.splitlines() if line.strip()],
        "env_template": env_template_keys(root), "commands": detect_commands(root),
        "wiki": wiki_facts(root), "changelog": changelog_file(root),
        "todo": {
            "path": _todo_label(todo_path, root),
            "items": read_todo_items(todo_text), "other_repos": other_repo_mentions(todo_text),
        },
        "settings_default_mode": _settings_default_mode(), "existing_roadmaps": roadmaps,
        "github_remote": github_remote(root), "synced_folder": doctor.synced_folder(root),
        "deploy_signals": signals, "dev_branch_exists": _branch_ref(root, "dev") is not None,
        "trunk_recommendation": trunk_recommendation(root, trunk_info, main_branch or "main", signals),
    }


# --------------------------------------------------------------------------
# other repositories (## Repos rows)
# --------------------------------------------------------------------------

LIVE_STATUSES: tuple[str, ...] = STATUSES[:-1]  # every status but `released`


def repo_home_path(
    path: Path, trunk: str, main_branch: str | None, keep_home: Path | None = None,
) -> tuple[Path, str]:
    """The checkout that holds a repository's trunk, and where it came from: `main` (the checkout
    itself, when the trunk is main); `checked-out` (a worktree where git already has the trunk,
    never the main checkout); `stored` (`keep_home`, a row's home that still exists); else `new`, `<worktree_root>/<main folder name>/<trunk>`, which
    refuses a `<worktree_root>/<main folder name>` that is a git checkout."""
    if trunk == main_branch:
        return path, "main"
    found = checked_out_worktree(path, trunk)
    if found is not None:
        return found, "checked-out"
    if keep_home is not None and keep_home.is_dir():
        return keep_home, "stored"
    return repo_folder(path) / trunk_folder_name(trunk), "new"


def live_roadmaps(path: Path, home: Path | None = None, trunk: str = "") -> list[str]:
    """Slugs of a repository's roadmaps still planning or running, read where its trunk is:
    `home`'s checkout when it exists, else `origin/<trunk>` through git in `path` (the main
    checkout may hold another branch), else `path`'s own checkout. An unreadable file is skipped."""
    sources: list[tuple[str, str | None]] = []
    if (home is None or not home.is_dir()) and trunk:
        listing = gs._git_out(["ls-tree", "--name-only", f"origin/{trunk}", f"{STATE_DIR}/"], path) or ""
        for name in sorted(n for n in listing.splitlines() if is_state_name(n)):
            sources.append((f"origin/{trunk}:{name}", gs._git_out(["show", f"origin/{trunk}:{name}"], path)))
    else:
        folder = (home if home is not None and home.is_dir() else path) / STATE_DIR
        for state_file in state_files(folder):
            try:
                sources.append((str(state_file), state_file.read_text(encoding="utf-8-sig")))
            except (OSError, UnicodeDecodeError):
                continue
    slugs: list[str] = []
    for source, text in sources:
        if text is None:
            continue
        try:
            state = parse_state(text, source)
        except RoadmapError:
            continue
        if state.header["status"] in LIVE_STATUSES:
            slugs.append(state.slug)
    return slugs


def probe_repo(path: Path, keep_home: Path | None = None) -> dict[str, Any]:
    """Facts for one other repository's Repos row. `path` must be the top of a git checkout."""
    if not path.is_dir():
        raise RoadmapError(f"{path.as_posix()} does not exist")
    top = gs._git_out(["rev-parse", "--show-toplevel"], path)
    if top is None:
        raise RoadmapError(f"{path.as_posix()} is not a git repository")
    if not gs._same_path(Path(top), path):
        raise RoadmapError(f"{path.as_posix()} is inside the repository at {top}; give its top folder")
    main_branch = gs.detect_main_branch(path)
    trunk_info = gs.detect_trunk(path, main_branch)
    trunk = trunk_info["trunk"]
    home, home_source = repo_home_path(path, trunk, main_branch, keep_home)
    claude_text, _ = _read_claude_md(path / "CLAUDE.md")
    env = path / ".env"
    return {
        "home_source": home_source,
        "name": _main_repo_name(path), "path": path.as_posix(), "trunk": trunk,
        "trunk_configured": trunk_info["configured"], "main_branch": main_branch,
        "home": home.as_posix(), "home_exists": home.is_dir(), "commands": detect_commands(path),
        "env_source": env.as_posix() if env.is_file() else "", "wiki": wiki_facts(path),
        "rules_permanent_ok": rules_check(claude_text, "<slug>", "<home>")["permanent_ok"],
        "live_roadmaps": live_roadmaps(path, home, trunk),
    }


_main_checkout_of = main_checkout  # find_repo_candidates' parameter shadows the name


def find_repo_candidates(name: str, main_checkout: Path) -> list[Path]:
    """Existing folders named `name`: beside the main checkout, then beside the main checkout
    of each repository whose roadmap the registry lists (where this machine keeps repos)."""
    candidates = [main_checkout.parent / name]
    for entry in registry_list():
        candidates.append(_main_checkout_of(Path(str(entry["home"]))).parent / name)
    found: list[Path] = []
    for candidate in candidates:
        if candidate.is_dir() and not any(gs._same_path(candidate, seen) for seen in found):
            found.append(candidate)
    return found


def add_repo(state: State, name: str, path: Path) -> dict[str, Any]:
    """Probe `path` and write (or rewrite) the Repos row `name`; the probe runs before any write."""
    if not REPO_NAME_RE.match(name):
        raise RoadmapError(f"repo name {name!r}: use letters, digits, '_', '.' and '-'")
    existing = next((row for row in state.repos if row["name"] == name), None)
    # a home that still exists is kept; only a home the layout would compute is replaced by it
    facts = probe_repo(path, Path(existing["home"]) if existing is not None and existing["home"] else None)
    values = {
        "name": name, "path": facts["path"], "trunk": facts["trunk"], "home": facts["home"],
        "setup-install": facts["commands"]["install"], "setup-checks": facts["commands"]["checks"],
        "setup-env-source": facts["env_source"],
    }
    for key, value in values.items():
        check_value("repo", key, value)
    if existing is None:
        state.repos.append({col: "" for col in REPO_COLUMNS} | values)
    else:
        existing.update(values)  # setup-port-base is the user's: an update keeps it
    append_log(state, f"repo {name} added")
    return {"repo": repo_row(state, name), "updated": existing is not None, "probe": facts}


# --------------------------------------------------------------------------
# manifest (Phase 2)
# --------------------------------------------------------------------------


def topo_order(deps: dict[str, list[str]]) -> list[str]:
    """Dispatch order: dependencies first, table order breaks ties. A need that is not a key
    of ``deps`` (a parked slice) does not hold a slice back. A cycle is spelled out."""
    graph = {node: [n for n in needs if n in deps] for node, needs in deps.items()}
    order: list[str] = []
    remaining = dict(graph)
    while remaining:
        ready = [node for node, needs in remaining.items() if all(n in order for n in needs)]
        if not ready:
            # every remaining node waits on another remaining node: walk until a node repeats
            node = next(iter(remaining))
            path = [node]
            while True:
                node = next(n for n in remaining[node] if n in remaining)
                if node in path:
                    path.append(node)
                    break
                path.append(node)
            raise RoadmapError("cycle: " + " -> ".join(path[path.index(node):]))
        for node in ready:
            order.append(node)
            del remaining[node]
    return order


def is_bookkeeping(path: str) -> bool:
    return any(fnmatchcase(path, pattern) or path == pattern.rstrip("/*") for pattern in BOOKKEEPING_GLOBS)


def _root_file(root: Path, name: str) -> bool:
    """`name` is a file at the repo root, by its exact spelling (a case-insensitive disk would
    say `changelog.md` is `CHANGELOG.md`, and `git add` would then stage a path that is not there)."""
    try:
        return name in os.listdir(root) and (root / name).is_file()
    except OSError:
        return False


def changelog_file(root: Path) -> str | None:
    """The repo's changelog at its root: `CHANGELOG.md` when present, else `AGENT_CHANGELOG.md`
    when it is the only one, else None. Roadmap never creates one."""
    return next((name for name in CHANGELOG_NAMES if _root_file(root, name)), None)


def tail_paths(root: Path, note: Path | None) -> dict[str, Any]:
    """The tail's closing commit (tail.md step 7): CLAUDE.md, TODOS.md, the changelog file,
    docs/roadmap and the step 4 raw note, each kept only when it exists and git would stage it
    (an ignored untracked path makes `git add` refuse the whole list)."""
    changelog = changelog_file(root)
    skipped: list[dict[str, str]] = []
    paths: list[str] = []
    for name in ("CLAUDE.md", "TODOS.md", *([changelog] if changelog else [])):
        if _root_file(root, name):
            paths.append(name)
        else:
            skipped.append({"path": name, "reason": "missing"})
    if (root / STATE_DIR).is_dir():
        paths.append(STATE_DIR)
    if note is not None:
        try:
            rel = note.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            raise RoadmapError(f"--note {note.as_posix()} is outside {root.as_posix()}") from None
        if note.is_file():
            paths.append(rel)
        else:
            skipped.append({"path": rel, "reason": "missing"})
    proc = gs._git(["check-ignore", "--", *paths], root) if paths else None
    ignored = set(proc.stdout.splitlines()) if proc is not None and proc.returncode == 0 else set()
    skipped += [{"path": p, "reason": "ignored"} for p in paths if p in ignored]
    paths = [p for p in paths if p not in ignored]
    return {
        "changelog": changelog, "paths": paths, "skipped": skipped,
        "command": "git add -- " + " ".join(shlex.quote(p) for p in paths),
    }


# --------------------------------------------------------------------------
# repo wiki (the roadwiki plugin's wiki at docs/wiki/) — roadmap only reads facts about it
# --------------------------------------------------------------------------

def wiki_facts(root: Path) -> dict[str, Any]:
    """present: docs/wiki/index.md exists. raw_notes: uncompiled notes in docs/wiki/raw/
    (README.md and archive/ are not notes)."""
    wiki = root / WIKI_DIR
    if not (wiki / "index.md").is_file():
        return {"present": False, "raw_notes": 0}
    raw = wiki / "raw"
    notes = [p for p in raw.glob("*.md") if p.is_file() and p.name != "README.md"] if raw.is_dir() else []
    return {"present": True, "raw_notes": len(notes)}


def wiki_script_path(name: str) -> Path:
    """One of the roadwiki plugin's scripts: `<roadwiki>/scripts/<name>` (asked fresh once when
    the cached folder lacks it)."""
    return plugin_path("roadwiki", "scripts", name)


def wiki_compile_script() -> str:
    """wiki_compile.py from the roadwiki plugin; '' when the plugin holds no such file."""
    path = wiki_script_path("wiki_compile.py")
    return path.as_posix() if path.is_file() else ""


def _prefix(path: str) -> tuple[str, bool]:
    """('src/api', True) for a glob like src/api/** or src/api/*; (path, False) for a plain path."""
    for suffix in ("/**", "/*"):
        if path.endswith(suffix):
            return path[: -len(suffix)], True
    return path, False


def paths_overlap(a: str, b: str) -> bool:
    if a == b:
        return True
    pa, ga = _prefix(a)
    pb, gb = _prefix(b)
    if ga and (pb == pa or pb.startswith(pa + "/")):
        return True
    if gb and (pa == pb or pa.startswith(pb + "/")):
        return True
    return fnmatchcase(a, b) or fnmatchcase(b, a)


def build_file_matrix(
    handoffs: dict[str, dict[str, Any]], repo_of: dict[str, str] | None = None
) -> dict[str, list[str]]:
    """Path or glob -> the slices owning an overlapping path. A path of a slice in another
    repository (`repo_of[sid]` non-empty) is keyed `<repo>:<path>` and compared only with paths
    of that same repository."""
    repo_of = repo_of or {}
    owned = [
        (sid, repo_of.get(sid, ""), path)
        for sid, block in handoffs.items() for path in block["files_owned"] if not is_bookkeeping(path)
    ]
    matrix: dict[str, set[str]] = {}
    for sid, repo, path in owned:
        key = f"{repo}:{path}" if repo else path
        matrix.setdefault(key, set()).add(sid)
        for other_sid, other_repo, other in owned:
            if other_sid != sid and other_repo == repo and paths_overlap(path, other):
                matrix[key].add(other_sid)
    return {path: sorted(ids) for path, ids in sorted(matrix.items())}


def overlap_pairs(handoffs: dict[str, dict[str, Any]], repo_of: dict[str, str] | None = None) -> list[tuple[str, str]]:
    """Each pair of this repository's slices that own an overlapping path, bookkeeping files
    excluded, once and sorted. Other-repo slices never count: they never enter the integration
    branch. A matrix row is not a pair list: its slices overlap its key, not each other."""
    repo_of = repo_of or {}
    owned = [
        (sid, path) for sid, block in handoffs.items() if not repo_of.get(sid, "")
        for path in block["files_owned"] if not is_bookkeeping(path)
    ]
    return sorted({(a, b) for a, path in owned for b, other in owned if a < b and paths_overlap(path, other)})


def choose_merge_policy(
    handoffs: dict[str, dict[str, Any]], repo_of: dict[str, str] | None = None, deps: dict[str, list[str]] | None = None
) -> str:
    """`integrate` when two of this repository's slices own an overlapping path and neither
    depends on the other, directly or through a chain: they could build at the same time.
    Otherwise `per-slice`: a slice is dispatched only once every slice it depends on is merged,
    cut from the trunk that holds them, so overlapping edits ordered by depends-on are serial."""
    deps = deps or {}

    def before(a: str, b: str) -> bool:
        return a in _reach(b, lambda node: deps.get(node, []))

    unordered = [pair for pair in overlap_pairs(handoffs, repo_of) if not before(*pair) and not before(pair[1], pair[0])]
    return "integrate" if unordered else "per-slice"


def _reach(start: str, step: Any) -> set[str]:
    """Every node reachable from `start` by `step(node) -> neighbours`, `start` excluded."""
    seen: set[str] = set()
    todo = [start]
    while todo:
        for nxt in step(todo.pop()):
            if nxt not in seen and nxt != start:
                seen.add(nxt)
                todo.append(nxt)
    return seen


def split_cross_repo_waves(state: State, deps: dict[str, list[str]]) -> list[dict[str, Any]]:
    """Under `integrate`, a wave holding owning slice A -> other-repo slice B -> owning slice C
    deadlocks: C merges with A through the one integration PR, but B needs A merged first and C
    needs B merged. Move the owning slices of the wave that transitively depend on such a B, and
    everything in the wave downstream of them, to the next wave; repeat until no wave holds the
    cycle. Mutates `wave` cells; returns one `{"ids", "to", "through"}` per move."""
    if state.header["merge-policy"] != "integrate":
        return []
    rows = {row["id"]: row for row in state.slices if is_work(row)}
    moves: list[dict[str, Any]] = []
    wave = 1
    while wave <= max((int(row["wave"] or "1") for row in rows.values()), default=0):
        members = [sid for sid, row in rows.items() if int(row["wave"] or "1") == wave]
        inside = set(members)

        def up(node: str) -> list[str]:
            return [dep for dep in deps.get(node, []) if dep in inside]

        def down(node: str) -> list[str]:
            return [sid for sid in members if node in deps.get(sid, [])]

        move: dict[str, Any] | None = None
        for through in members:
            if not slice_repo(rows[through]) or all(slice_repo(rows[sid]) for sid in _reach(through, up)):
                continue
            owning = {sid for sid in _reach(through, down) if not slice_repo(rows[sid])}
            if owning:
                ids = owning.union(*(_reach(sid, down) for sid in owning))
                move = {"ids": [sid for sid in members if sid in ids], "to": wave + 1, "through": through}
                break
        if move is None:
            wave += 1
            continue
        for sid in move["ids"]:
            rows[sid]["wave"] = str(move["to"])
        moves.append(move)
    return moves


def _and_join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


TRUNK_IS_MAIN_NOTE = " (its main branch: these merges land on `{main}` and may deploy a live site)"


def _main_note(repo: dict[str, Any]) -> str:
    """The note for a repository whose trunk is its own main branch (`main_branch`, `main`
    when not given), whatever that branch is called: each merge lands on it and may deploy."""
    main = repo.get("main_branch") or "main"
    return TRUNK_IS_MAIN_NOTE.format(main=main) if repo["trunk"] == main else ""


def headless_note(ids: list[str]) -> str:
    """The approval line's sentence for headless slices: their leads run commands without asking."""
    if not ids:
        return ""
    named = _and_join([f"`{sid}`" for sid in ids])
    return (
        f" It also starts the lead of {named} as a separate `claude -p` process in bypass mode, which runs commands on"
        " this machine without asking; to build it with an ordinary agent instead, say so before you type it."
    )


def approval_line(owner: dict[str, Any], others: list[dict[str, Any]], integrate: bool, wiki: bool) -> str:
    """The manifest's one-line standing approval: what typing `/roadmap:run` approves. `owner`
    is `{"name", "trunk", "count", "main_branch"}`; each other repository `{"name", "trunk",
    "count", "home", "home_exists", "main_branch"}`. With no other repository the line is the
    single-repo one. A repository whose trunk is its main branch gets the trunk-is-main note."""
    count, trunk = owner["count"], owner["trunk"]
    tail = ("the integration PR, " if integrate else "") + ("the wiki compile, " if wiki else "")
    if not others:
        return (
            f"Type `/roadmap:run` to create {count} worktrees and launch. That is the standing approval for the "
            f"slice PRs into `{trunk}`{_main_note(owner)}, {tail}and removing these {count} worktrees when merged."
        )
    where = _and_join([f"{count} worktrees in {owner['name']}"] + [
        f"{o['count']} in {o['name']}" + ("" if o["home_exists"] else f" (and its home `{o['home']}`)")
        for o in others
    ])
    trunks = _and_join([f"`{trunk}` of {owner['name']}{_main_note(owner)}"] + [
        f"`{o['trunk']}` of {o['name']}{_main_note(o)}" for o in others
    ])
    return (
        f"Type `/roadmap:run` to create {where}, and launch. That is the standing approval for the "
        f"slice PRs into {trunks}, {tail}and removing those worktrees when merged."
    )


def build_manifest(
    state: State, handoffs: dict[str, dict[str, Any]], owner: dict[str, Any] | None = None, wiki: bool = False
) -> dict[str, Any]:
    """Mutates ``state`` (rows, header, generated sections, Log) and returns the payload.
    Everything is validated and computed before the first write, so a refusal leaves the
    state as it was. An empty `contract` cell gets the rule (L, or an external dependency);
    an explicit yes or no stays. `owner` is `{"name", "trunk", "main_branch"}` of this repository."""
    owner = {"name": "the repo", "trunk": "the trunk", **(owner or {})}
    ids = {row["id"] for row in state.slices}
    repo_of = {row["id"]: slice_repo(row) for row in state.slices}
    deps: dict[str, list[str]] = {}
    for row in state.slices:
        if not is_work(row):
            continue
        name = repo_of[row["id"]]
        if name and not any(r["name"] == name for r in state.repos):
            raise RoadmapError(f"slice {row['id']}: repo {name} not in Repos; run repos add {name} --path <p>")
        merged_deps = list(dict.fromkeys(split_list(row["depends-on"]) + handoffs.get(row["id"], {}).get("depends_on", [])))
        for dep in merged_deps:
            if dep not in ids:
                raise RoadmapError(f"slice {row['id']} depends on unknown slice {dep!r}")
        deps[row["id"]] = merged_deps
    refuse_parked_deps(state.slices, deps)
    # handoff-derived blockers are recomputed from scratch: a gate a re-planned slice no longer
    # names drops off, a moved gate follows the slice; the triage `blocks` column is untouched
    derived: dict[str, list[str]] = {g["id"]: [] for g in state.gates}
    for sid, block in handoffs.items():
        for gate_id in block.get("gates", []):
            if gate_id not in derived:
                raise RoadmapError(f"slice {sid}: handoff names unknown gate {gate_id!r}")
            derived[gate_id].append(sid)
    for g in state.gates:
        # a handoff that names a gate makes it a slice gate, and a slice gate may not wait for the release
        if derived[g["id"]] and parse_ready_when(g.get("ready-when", ""))[0] == "released":
            raise RoadmapError(
                f"slice {derived[g['id']][0]}: handoff names gate {g['id']}, which waits for status:released: a slice"
                f" cannot wait for a task after the release; drop {g['id']} from the handoff's gates, or give the gate"
                f" another ready-when (set gate {g['id']} ready-when=<value>)"
            )
    order = topo_order(deps)
    matrix = build_file_matrix(handoffs, repo_of)
    # one integration mechanism: two slices of one other repository that own the same path must
    # be serialised (the second is cut after the first merges), never integrated together
    for key, sharing in matrix.items():
        name = repo_of.get(sharing[0], "")
        for pos, a in enumerate(sharing):
            for b in sharing[pos + 1:]:
                if name and a not in _reach(b, lambda n: deps.get(n, [])) and b not in _reach(a, lambda n: deps.get(n, [])):
                    raise RoadmapError(f"{name}: {a} and {b} share {key[len(name) + 1:]}; serialise them with depends-on")
    policy = choose_merge_policy(handoffs, repo_of, deps)

    for row in state.slices:
        if row["id"] in deps:
            row["depends-on"] = ", ".join(deps[row["id"]])
        if row["id"] in handoffs:
            block = handoffs[row["id"]]
            row["size"] = block["size"]  # never `lead`: a headless lead asks for no permission, so only the user picks it
            if is_work(row) and not row["contract"]:
                row["contract"] = "yes" if block["size"] == "L" or block.get("external", "none") != "none" else "no"
    for g in state.gates:
        g["handoff-blocks"] = ", ".join(derived[g["id"]])
        # a gate a plan names holds that slice: advisory gates hold nothing, so it becomes a slice gate
        if g["kind"] == "advisory" and derived[g["id"]]:
            g["kind"] = "slice"
            append_log(state, f"gate {g['id']} kind -> slice (named by {', '.join(derived[g['id']])})")
    wave = int(state.header["wave"] or "1")
    state.header["merge-policy"] = policy
    wave_moves = split_cross_repo_waves(state, deps)
    for move in wave_moves:
        append_log(
            state, f"wave split: {', '.join(move['ids'])} moved to wave {move['to']}: cross-repo edge through {move['through']}"
        )
    state.header["integration-branch"] = integration_branch_name(state.slug, wave) if policy == "integrate" else "none"
    state.sections["Dependency table"] = "\n".join(
        ["| id | depends-on | order |", "|---|---|---|"]
        + [f"| {sid} | {', '.join(deps[sid]) or 'none'} | {rank} |" for rank, sid in enumerate(order, start=1)]
    )
    overlaps = {path: ids_ for path, ids_ in matrix.items() if len(ids_) > 1}
    state.sections["Shared-file matrix"] = "\n".join(
        ["| path | slices | overlap |", "|---|---|---|"]
        + [f"| {path} | {', '.join(ids_)} | {'!' if len(ids_) > 1 else ''} |" for path, ids_ in matrix.items()]
    )
    lanes = [f"repo: {', '.join(sid for sid in order if not repo_of[sid]) or 'none'}"]
    for name in dict.fromkeys(repo_of[sid] for sid in order if repo_of[sid]):
        lanes.append(f"other:{name}: {', '.join(sid for sid in order if repo_of[sid] == name)}")
    for lane in dict.fromkeys(g["lane"] for g in state.gates):
        lanes.append(f"{lane}: {', '.join(g['id'] for g in state.gates if g['lane'] == lane)}")
    state.sections["Lanes"] = "\n".join(lanes)
    state.sections["Pre-flight checklist"] = "\n".join(
        f"- [{'x' if g['ticked'] == 'yes' else ' '}] {g['id']} ({g['owner']}) blocks: {', '.join(gate_blocks(g)) or _checklist_free(g)}"
        f" — done when: {g['done-when']}"
        for g in state.gates
    )
    previous = state.sections.get("Success criteria", "")
    # a manual smoke line survives only when someone wrote a real one; nothing is derived for it
    smoke = next((line for line in previous.splitlines() if line.startswith("- manual smoke:")), None)
    criteria = [checks_line(state)]
    criteria += [
        f"- {repo_of[sid] + ':' if repo_of[sid] else ''}{sid}: {handoffs[sid]['verify']}" for sid in order if sid in handoffs
    ]
    if smoke is not None and smoke.removeprefix("- manual smoke:").strip() != "(fill in)":
        criteria.append(smoke)
    state.sections["Success criteria"] = "\n".join(criteria)
    if state.header["status"] in ("setup", "planning", "tuning"):  # a tune round reaches the approval line too
        set_status(state, "manifest")
    append_log(state, f"manifest: policy {policy}, order {' > '.join(order) or 'none'}")
    # worktrees this wave creates, per repository ("" is this one, plus the integration worktree)
    in_wave = [row for row in state.slices if is_work(row) and int(row["wave"] or "1") == wave]
    counts = {"": sum(1 for row in in_wave if not repo_of[row["id"]]) + (1 if policy == "integrate" else 0)}
    for row in in_wave:
        if repo_of[row["id"]]:
            counts[repo_of[row["id"]]] = counts.get(repo_of[row["id"]], 0) + 1
    repos_named = [name for name in counts if name]
    others = []
    for name in repos_named:
        repo = repo_row(state, name)
        path = Path(repo["path"]) if repo["path"] else None
        others.append({
            "name": name, "trunk": repo["trunk"], "count": counts[name], "home": repo["home"],
            "home_exists": bool(repo["home"]) and Path(repo["home"]).is_dir(),
            "main_branch": (gs.detect_main_branch(path) if path is not None and path.is_dir() else None) or "main",
        })
    approved = set(split_list(state.header["approved-repos"]))
    rows = {row["id"]: row for row in state.slices}
    # later waves too: the run goes on to them without another approval
    headless = [row["id"] for row in state.slices
                if is_work(row) and row["lead"] == "headless" and int(row["wave"] or "1") >= wave]
    return {
        "policy": policy, "integration_branch": state.header["integration-branch"], "order": order,
        "overlaps": overlaps,
        "contract_recommended": [sid for sid in order if handoffs.get(sid, {}).get("size") == "L"],
        "gates_open": [g["id"] for g in state.gates if g["ticked"] != "yes"],
        "slices_without_plan": [row["id"] for row in state.slices if not row["plan"]],
        "concurrency": effective_concurrency(state),
        "contract": {sid: rows[sid]["contract"] for sid in order if sid in handoffs},
        "worktree_count": sum(counts.values()),
        "worktree_counts": counts,
        "repos_named": repos_named,
        "wave_moves": wave_moves,
        # a first run approves at status manifest; a running roadmap stops only for a new repository
        "needs_approval": state.header["status"] != "running" or bool(set(repos_named) - approved),
        "approval_line": approval_line(
            {**owner, "count": counts[""]}, others, policy == "integrate", wiki,
        ) + headless_note(headless),
        "headless": headless,
    }


# --------------------------------------------------------------------------
# run support (Phase 3): preflight and dispatch
# --------------------------------------------------------------------------


def _wave_rows(state: State, payload: dict[str, Any]) -> list[dict[str, Any]]:
    wave = int(state.header["wave"] or "1")
    return [s for s in payload["slices"] if is_work(s) and int(s.get("wave") or "1") <= wave]


def gate_enforced(gate: dict[str, str]) -> bool:
    """Only a `slice` gate holds dispatch. The run never waits on an advisory gate; the close asks once (one due
    before the review holds `/roadmap:done`, `close_holds`). Release gates are the review's checks, which
    `/roadmap:done`'s go confirms."""
    return gate["kind"] == "slice"


def _open_gate_for(slice_id: str, state: State) -> str | None:
    for g in state.gates:
        if g["ticked"] != "yes" and gate_enforced(g) and slice_id in gate_blocks(g):
            return g["id"]
    return None


# setup writes env-key gates as `<KEY> in .env ...`; matched against the gate's done-when
ENV_GATE_RE = re.compile(r"^([A-Z][A-Z0-9_]*) in \.env\b")


def env_has_key(env_path: Path, key: str) -> bool:
    """A line `KEY=<non-empty value>` (an `export ` prefix and quotes allowed). The value is
    only tested for emptiness: never returned, never logged."""
    try:
        text = env_path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return False
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        name, sep, value = line.partition("=")
        if sep and name.strip() == key and value.strip().strip("\"'").strip():
            return True
    return False


def gate_later(state: State, gate_id: str) -> dict[str, Any]:
    """`gates later <id>`: an open `advisory` gate waits for the release (`ready-when` status:released).
    The Log line keeps the value it had, so the move can be read back. A gate already there is left as
    it is (`moved` false, no Log line); a ticked gate and a `slice` or `release` gate are refused."""
    gate = gate_row(state, gate_id)
    if gate["ticked"] == "yes":
        raise RoadmapError(f"gates later {gate_id}: the gate is ticked; only an open gate moves after the release")
    if gate["kind"] != "advisory":
        raise RoadmapError(
            f"gates later {gate_id}: the gate is kind {gate['kind']}; only an advisory gate moves after the release"
            + (": a slice gate holds slices the run builds before it" if gate["kind"] == "slice"
               else ": a release gate is the look at the result before it")
        )
    was = gate.get("ready-when", "")
    if parse_ready_when(was)[0] == "released":
        return {"id": gate_id, "ready_when": "status:released", "was": was, "moved": False}
    gate["ready-when"] = "status:released"
    append_log(state, f"gate {gate_id} later: after the release (ready-when was {was or 'empty'})")
    return {"id": gate_id, "ready_when": "status:released", "was": was, "moved": True}


def auto_tick_gates(state: State, env_path: Path) -> list[str]:
    """Tick every open `slice` gate whose done-when names an env key that `env_path` holds."""
    ticked: list[str] = []
    for g in state.gates:
        if g["ticked"] == "yes" or not gate_enforced(g):
            continue
        match = ENV_GATE_RE.match(g["done-when"])
        if match and env_has_key(env_path, match.group(1)):
            g["ticked"] = "yes"
            append_log(state, f"gate {g['id']} ticked (key in .env)")
            ticked.append(g["id"])
    return ticked


# --------------------------------------------------------------------------
# fixes: what a failing preflight or release row needs, and whether the agent may run it
# --------------------------------------------------------------------------

# auto: always safe, run and reported in one line; ask: carries a warning, run after a `yes`;
# user: needs the user's hands (a login, a decision, their own uncommitted work)
FIX_KINDS: tuple[str, ...] = ("auto", "ask", "user")
# rows whose fixes run first: a fast-forward of a trunk that is not checked out must happen
# before `git switch` makes it the current branch
FIX_ORDER: tuple[str, ...] = ("trunk_synced", "main_synced", "main_ahead_of_trunk", "on_trunk", "wave_planned")
SCRIPT_PATH = Path(__file__).resolve()


def _cmd(*argv: str) -> str:
    """One shell line, quoted so Git Bash and PowerShell both read it as `argv`."""
    return " ".join(shlex.quote(arg) for arg in argv)


# the script's own commands a fix may run (the `wave_planned` fix, the trunk's `trunk push`), after the
# interpreter and path
OWN_FIX_ARGS: tuple[tuple[str, ...], ...] = (("set", "header", "status=planning"), ("trunk", "push"))
# a model id as the orchestrator's system prompt names it: one token, no space and no quote
MODEL_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:\[\]-]*")


def _own_window_fix(args: list[str]) -> bool:
    """`compact-window write --model <id>`: the `compact window` fix, for one well-formed model id."""
    return len(args) == 4 and args[:3] == ["compact-window", "write", "--model"] and MODEL_ID_RE.fullmatch(args[3]) is not None


def check_model_id(model: str) -> str:
    if not MODEL_ID_RE.fullmatch(model) or not base_model_id(model):
        raise RoadmapError(f"--model {model!r}: a model id is one token of letters, digits and . _ : [ ] -")
    return model


def base_model_id(model: str) -> str:
    """The id without one trailing `[...]` suffix (`claude-x[1m]` -> `claude-x`): Claude Code matches a
    `modelSettings` key on that base id, on the session's side and on the key's side."""
    return re.sub(r"\[[^\[\]]*\]$", "", model)


def _refspec_reason(arg: str) -> str | None:
    if arg.startswith("+"):
        return f"forced refspec {arg}"
    if arg.startswith(":"):
        return f"delete refspec {arg}"
    return None


def unsafe_fix_reason(command: str) -> str | None:
    """Why a fix command may not run, or None. An allow-list, exactly what the fixes build:
    `git switch <branch>`, `git pull --ff-only`, `git fetch <remote> <refspec>...` and
    `git push <remote> <refspec>...` without options or a `+`/`:`-leading refspec,
    `git merge [--no-edit] [--no-ff] [-m <message>] <ref>`, and this script's own
    `set header status=planning`, `trunk push` or `compact-window write --model <id>` run by this interpreter.
    Anything else is refused: another
    program or subcommand, any git global option before the subcommand, any other flag."""
    try:
        argv = shlex.split(command)
    except ValueError as exc:
        return f"unparseable command ({exc})"
    if not argv:
        return "empty command"
    if argv[0] != "git":
        own = (
            len(argv) >= 2 and _norm_path(Path(argv[0])) == _norm_path(Path(sys.executable))
            and _norm_path(Path(argv[1])) == _norm_path(SCRIPT_PATH)
        )
        if own and (tuple(argv[2:]) in OWN_FIX_ARGS or _own_window_fix(argv[2:])):
            return None
        return f"a command other than git: {argv[0]}"
    if len(argv) < 2 or argv[1].startswith("-"):
        return f"git global option {argv[1] if len(argv) > 1 else '(none)'}"
    sub, args = argv[1], argv[2:]
    if sub == "switch":
        return None if len(args) == 1 and not args[0].startswith("-") else f"git switch {' '.join(args)}"
    if sub == "pull":
        return None if args == ["--ff-only"] else f"git pull {' '.join(args)}"
    if sub in ("fetch", "push"):
        if not args:
            return f"git {sub} without a remote"
        for arg in args:
            if arg.startswith("-"):
                return arg
            reason = _refspec_reason(arg)
            if reason:
                return reason
        return None
    if sub == "merge":
        positional: list[str] = []
        rest = list(args)
        while rest:
            arg = rest.pop(0)
            if arg in ("--no-edit", "--no-ff"):
                continue
            if arg == "-m" and rest:
                rest.pop(0)
                continue
            if arg.startswith("-"):
                return arg
            positional.append(arg)
        return None if len(positional) == 1 else f"git merge {' '.join(positional) or '(no ref)'}"
    return f"git {sub}"


def make_fix(kind: str, commands: list[str], cwd: Path | str, note: str) -> dict[str, Any]:
    if kind not in FIX_KINDS:
        raise RoadmapError(f"fix kind {kind!r} not in {FIX_KINDS}")
    for command in commands:
        reason = unsafe_fix_reason(command)
        if reason:
            raise RoadmapError(f"refusing a fix that uses {reason}: {command}")
    return {"kind": kind, "commands": list(commands) if kind != "user" else [], "cwd": Path(cwd).as_posix(), "note": note}


def _worst_kind(kinds: list[str]) -> str:
    return max(kinds, key=FIX_KINDS.index) if kinds else "auto"


def _unpushed_count(ref: str, root: Path) -> int:
    out = gs._git_out(["rev-list", "--count", ref, "--not", "--remotes"], root)
    return int(out) if out and out.isdigit() else 0


def _switch_note(branch: str, root: Path) -> str:
    """The safety fact of a `git switch` away from `branch` on a clean tree."""
    if branch in ("", "?", "HEAD"):
        return "tree clean; HEAD is detached"
    unpushed = _unpushed_count(f"refs/heads/{branch}", root)
    if unpushed:
        return f"tree clean; {branch} keeps its {unpushed} unpushed commits"
    return f"tree clean; {branch} keeps its commits (all pushed)"


# the librarian's commit, as the roadwiki compile skill writes it: `Compile <author> <slug>`, the
# raw note's author (a branch or slice id) and its kebab slug, not the roadmap's
COMPILE_SUBJECT_RE = re.compile(r"^Compile [A-Za-z0-9][A-Za-z0-9._/-]* [a-z0-9][a-z0-9-]*$")


def _bookkeeping_commit(sha: str, subject: str, slug: str, root: Path) -> bool:
    """A commit only the roadmap makes: `Update roadmap <slug>`, or a librarian
    `Compile <author> <slug>` that touches nothing outside `docs/wiki/` (so a user's own
    "Compile the shaders" never counts)."""
    if subject == f"Update roadmap {slug}":
        return True
    if not COMPILE_SUBJECT_RE.match(subject):
        return False
    out = gs._git_out(["diff-tree", "--no-commit-id", "--name-only", "-r", "--root", sha], root)
    paths = [line for line in (out or "").splitlines() if line.strip()]
    return out is not None and all(p.startswith(WIKI_DIR + "/") for p in paths)


def trunk_sync_fix(root: Path, trunk: str, slug: str, on_trunk: bool) -> dict[str, Any]:
    """The fix for a local trunk that is not origin's: a fast-forward when only behind; a push
    when only ahead (auto with `trunk push` when every unpushed commit is bookkeeping, else ask
    with the subjects); when diverged, `trunk push`, which replays the bookkeeping commits onto
    origin's trunk (auto), or else a merge of origin's trunk and a push (ask); user while home
    is on another branch."""
    remote = f"refs/remotes/origin/{trunk}"
    if not gs._ref_exists(remote, root):
        return make_fix("user", [], root, f"origin/{trunk} does not exist: push {trunk} once by hand")
    behind, ahead = gs._origin_pair(trunk, root)
    log = gs._git_out(["log", "--format=%H %s", f"{remote}..refs/heads/{trunk}"], root) or ""
    commits: list[tuple[str, str]] = []
    for line in log.splitlines():
        if line.strip():
            sha, _, subject = line.partition(" ")
            commits.append((sha, subject))
    subjects = [subject for _, subject in commits]
    listed = "; ".join(subjects[:5]) + (f"; and {len(subjects) - 5} more" if len(subjects) > 5 else "")
    if behind and not ahead:
        # a branch that is not checked out is fast-forwarded by a fetch refspec; git refuses a
        # fetch into the current branch, so the checked-out trunk is pulled instead
        commands = [_cmd("git", "pull", "--ff-only")] if on_trunk else [_cmd("git", "fetch", "origin", f"{trunk}:{trunk}")]
        return make_fix("auto", commands, root, f"behind origin/{trunk} by {behind}, nothing unpushed: a fast-forward")
    bookkeeping = all(_bookkeeping_commit(sha, subject, slug, root) for sha, subject in commits)
    own_push = [_cmd(Path(sys.executable).as_posix(), SCRIPT_PATH.as_posix(), "trunk", "push")]
    if ahead and not behind:
        if bookkeeping:
            return make_fix("auto", own_push, root, f"{ahead} unpushed commits, each roadmap bookkeeping: push them")
        return make_fix("ask", [_cmd("git", "push", "origin", f"{trunk}:{trunk}")], root,
                        f"{ahead} unpushed commits on {trunk}: {listed}")
    note = f"{trunk} diverged from origin/{trunk}: ahead {ahead} ({listed}), behind {behind}"
    if not on_trunk:
        return make_fix("user", [], root, f"{note}; switch home to {trunk} first")
    if bookkeeping:
        return make_fix("auto", own_push, root, f"{note}: each roadmap bookkeeping, replayed onto origin/{trunk}, then pushed")
    commands = [_cmd("git", "merge", "--no-edit", f"origin/{trunk}"), _cmd("git", "push", "origin", f"{trunk}:{trunk}")]
    return make_fix("ask", commands, root, f"{note}: merges origin/{trunk} into {trunk}, then pushes")


# --------------------------------------------------------------------------
# trunk push: the one push of the trunk, with a replay when another machine pushed first
# --------------------------------------------------------------------------

# the files two machines both append to: a replay keeps both sides' lines (git's union merge). TODOS.md is not one:
# git's union writes a last line or a run of four equal lines both sides added only once, so a task could lose its
# indented lines; it merges as text, and `_resolve_todos_conflict` settles a conflict task by task
TODOS_FILE = "TODOS.md"
UNION_PATHS: tuple[str, ...] = (*CHANGELOG_NAMES, f"{WIKI_DIR}/index.md", f"{WIKI_DIR}/log.md")
PUSH_ATTEMPTS = 3
TAKEN_OVER = "roadmap {slug} was taken over by {label}: this machine no longer runs it"
# fetch, rebase and push reach the network or rewrite the tree: git's default 30 seconds is too short
TRUNK_PUSH_TIMEOUT_S = 300


def _unpushed(root: Path, trunk: str) -> list[tuple[str, str, int]]:
    """`(sha, subject, parent count)` of each commit of `origin/<trunk>..<trunk>`, newest first."""
    out = gs._git_out(
        ["log", "--format=%H %P%x09%s", f"refs/remotes/origin/{trunk}..refs/heads/{trunk}"], root,
    )
    if out is None:
        raise RoadmapError(f"cannot list the unpushed commits of the trunk {trunk}")
    commits = []
    for line in out.splitlines():
        if line.strip():
            shas, _, subject = line.partition("\t")
            sha, *parents = shas.split()
            commits.append((sha, subject, len(parents)))
    return commits


def _teammates_file_in(sha: str, slug: str, root: Path) -> str | None:
    """The slug of another roadmap whose state file or `.you.md` file the commit `sha` changes, else None.
    A merge lists no path (git's default for a merge), so it is never refused here."""
    out = gs._git_out(["diff-tree", "--no-commit-id", "--name-only", "-r", "--root", "-z", sha], root)
    for path in (out or "").split("\0"):
        folder, _, name = path.rpartition("/")
        if folder != STATE_DIR:
            continue
        other = name[: -len(YOU_SUFFIX)] if name.endswith(YOU_SUFFIX) else name[:-3] if name.endswith(".md") else ""
        if other and other != slug and ID_RE.match(other):
            return other
    return None


def _owner_at(root: Path, rev: str, slug: str) -> tuple[str, str] | None:
    """`(id, label)` of the owner in the copy of the state file `slug` at `rev`, read as a sketch; None
    when that copy cannot be read."""
    text = gs._git_out(["show", f"{rev}:{STATE_DIR}/{slug}.md"], root)
    if text is None:
        return None
    sketch = sketch_roadmap(text, slug)
    return sketch["owner_id"], sketch["owner_label"]


def taken_over(root: Path, trunk: str, slug: str) -> tuple[str, str] | None:
    """The owner `(id, label)` that `origin/<trunk>`'s copy of the state file `slug` names, when that id is
    neither this installation's nor the one in the copy at the merge base of `<trunk>` and `origin/<trunk>`;
    else None, and None when a copy cannot be read. The machine that is taking a roadmap over is never told:
    until its own push lands, origin names the old owner, as the base does. It does not fetch."""
    try:
        base = gs._git_out(["merge-base", f"refs/heads/{trunk}", f"refs/remotes/origin/{trunk}"], root)
        if not base:
            return None
        theirs = _owner_at(root, f"refs/remotes/origin/{trunk}", slug)
        before = _owner_at(root, base, slug)
    except (gs.GitStateError, OSError, ValueError):
        return None
    if theirs is None or before is None or not theirs[0]:
        return None
    if theirs[0] in (installation_id(), before[0]):
        return None
    return theirs


def _replays_takeover(root: Path, trunk: str, slug: str, base: str) -> bool:
    """The trunk's unpushed commits take the roadmap `slug` over: its state file is at the merge base `base`, the
    trunk's copy names this installation as owner, and the base's copy names another id (an empty one included: a
    file from before the owner key). A new roadmap and an ordinary push do not. Any failure to read a copy is False."""
    try:
        before = _owner_at(root, base, slug)
        mine = _owner_at(root, f"refs/heads/{trunk}", slug)
        return before is not None and mine is not None and mine[0] == installation_id() and before[0] != mine[0]
    except (RoadmapError, gs.GitStateError, OSError, ValueError):
        return False


def _git_in_english(args: list[str], cwd: Path, timeout: int) -> subprocess.CompletedProcess[str]:
    """`gs._git` with git's messages in English, for a caller that reads them (`rejected]`): the locale is
    pinned in this one call's environment, never in the process's own."""
    english = {**os.environ, "LC_ALL": "C", "LANGUAGE": "C"}
    try:
        return subprocess.run(
            ["git", *args], capture_output=True, encoding="utf-8", errors="replace", cwd=str(cwd),
            timeout=timeout, env=english,
        )
    except FileNotFoundError as exc:
        raise gs.GitStateError("executable not found: git") from exc
    except subprocess.TimeoutExpired as exc:
        raise gs.GitStateError(f"git timed out after {timeout}s: {' '.join(args)}") from exc
    except OSError as exc:
        raise gs.GitStateError(f"failed to run git: {exc}") from exc


def _push_trunk(root: Path, trunk: str) -> subprocess.CompletedProcess[str]:
    """The script's one push of the trunk: a plain fast-forward of `origin/<trunk>`, never forced. Git's
    messages come in English: whether origin refused it is read from them."""
    return _git_in_english(["push", "origin", f"{trunk}:{trunk}"], root, TRUNK_PUSH_TIMEOUT_S)


def _rebasing(root: Path) -> bool:
    """A rebase is in progress in the checkout `root`."""
    for name in ("rebase-merge", "rebase-apply"):
        found = gs._git_out(["rev-parse", "--git-path", name], root)
        if found and (Path(found) if Path(found).is_absolute() else root / found).exists():
            return True
    return False


def _first_line(text: str) -> str:
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    return next((line for line in lines if line.lower().startswith(("error", "fatal"))), lines[0] if lines else "")


# git's progress lines, which a remote also sends on `remote:` lines and which never say why a push failed
PROGRESS_RE = re.compile(r"^(?:Counting|Compressing|Writing|Resolving|Enumerating|Total|Delta|Processing)\b")


def _push_reason(stderr: str) -> str:
    """The line of a refused push's stderr that says why: a `remote: error` line, else the remote's last
    other message line (a hook's own words), else the `! [remote rejected]` or `! [rejected]` line."""
    lines = [line.strip() for line in (stderr or "").splitlines() if line.strip()]
    remote = [line for line in lines if line.startswith("remote:")
              and line[len("remote:"):].strip() and not PROGRESS_RE.match(line[len("remote:"):].strip())]
    errors = [line for line in remote if line[len("remote:"):].strip().lower().startswith("error")]
    rejected = [line for line in lines if "rejected]" in line]
    return (errors or remote[-1:] or rejected or [_first_line(stderr)])[0]


def _changed_paths(args: list[str], root: Path) -> list[str]:
    out = gs._git_out([*args, "--name-only", "--no-renames", "-z"], root)
    return [path for path in (out or "").split("\0") if path]


def _replay(root: Path, trunk: str, slug: str, refused: str) -> int:
    """After a rejected push, under the state file's lock: fetch, check, and rebase this machine's unpushed
    commits onto `origin/<trunk>`, keeping local changes (`--autostash`) and both sides' lines of
    `UNION_PATHS`. Returns the number of commits rebased. When the fetch brought nothing (origin refused
    the push without moving: a protected trunk, a hook), the push fails at once with `refused`, git's
    reason. A rebase that stops on conflicts goes on when each conflicted path is one the replay settles
    and each is settled: this roadmap's own state file, when the text above its Log merges
    (`_resolve_own_state_conflict`), and `CLAUDE.md` at the root, when the only conflict is its Roadmap
    sessions section (`_resolve_rules_conflict`), and `TODOS.md`, both sides' tasks kept, each with its own lines
    (`_resolve_todos_conflict`). When the commits take this roadmap over (`_replays_takeover`),
    git never merges the text of its state file itself: the replay's attributes unset `merge` for it, so a commit
    that changed it stops whenever origin changed it too, and `_resolve_own_state_conflict` settles it, the
    taker's machine values kept. Any other rebase that stops is aborted, which puts the
    branch, the index and the local changes back, a file already settled included. The error names every
    conflicted path. Every refusal touches nothing."""
    fetched = gs._git(["fetch", "origin"], root, timeout=TRUNK_PUSH_TIMEOUT_S)
    if fetched.returncode != 0:
        raise RoadmapError(f"cannot replay onto origin/{trunk}: git fetch origin failed: {_first_line(fetched.stderr)}")
    owner = taken_over(root, trunk, slug)
    if owner is not None:
        raise RoadmapError(TAKEN_OVER.format(slug=slug, label=owner_name(*owner)))
    if gs._git(["merge-base", "--is-ancestor", f"refs/remotes/origin/{trunk}", f"refs/heads/{trunk}"], root).returncode == 0:
        raise RoadmapError(f"git push origin {trunk}:{trunk} failed: {refused}")
    commits = _unpushed(root, trunk)
    if any(parents > 1 for _, _, parents in commits):
        raise RoadmapError(f"the trunk {trunk} holds an unpushed merge: push it by hand")
    # a wiki compile commit is replayed as any other: a compile is not a pure rebuild (the pages are prose)
    if gs.current_branch(root) != trunk:
        raise RoadmapError(f"cannot replay onto origin/{trunk}: home ({root.as_posix()}) is not on the trunk {trunk}: switch to {trunk} first")
    if _rebasing(root):
        raise RoadmapError(f"cannot replay onto origin/{trunk}: a rebase is in progress in home ({root.as_posix()})")
    base = gs._git_out(["merge-base", f"refs/heads/{trunk}", f"refs/remotes/origin/{trunk}"], root)
    if not base:
        raise RoadmapError(f"cannot replay onto origin/{trunk}: {trunk} and origin/{trunk} share no commit")
    staged = _changed_paths(["diff", "--cached"], root)  # the autostash would put them back unstaged
    if staged:
        raise RoadmapError(f"cannot replay onto origin/{trunk}: {', '.join(staged)} are staged: commit or unstage them")
    local = set(_changed_paths(["diff", "HEAD"], root))  # tracked files only: untracked ones are left out
    met = sorted(local & set(_changed_paths(["diff", base, f"refs/remotes/origin/{trunk}"], root)))
    if met:
        raise RoadmapError(
            f"cannot replay onto origin/{trunk}: {', '.join(met)} have local changes that the trunk also changed:"
            " commit or stash them"
        )
    own = f"{STATE_DIR}/{slug}.md"
    # a takeover: the old machine's values that git would merge in cleanly are put back by the settler below
    takes_over = _replays_takeover(root, trunk, slug, base)
    handle, name = tempfile.mkstemp(prefix="roadmap-union-", suffix=".attributes")
    attributes = Path(name)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as out:
            out.write("".join(f"/{path} merge=union\n" for path in UNION_PATHS))
            if takes_over:
                out.write(f"/{own} -merge\n")
        rebased = _rebase_trunk(root, trunk, attributes)
        settlers: dict[str, Callable[[], bool]] = {
            # both machines changed this roadmap's own state file (a takeover over the old owner's last bookkeeping):
            # merged, the Log lines of both kept, and a taker's machine values kept
            own: lambda: _resolve_own_state_conflict(root, own),
            # both machines changed the Roadmap sessions section of CLAUDE.md (two roadmaps' `rules install`):
            # origin's section, with this roadmap's change made again
            RULES_FILE: lambda: _resolve_rules_conflict(root, slug),
            # both machines changed the same place in TODOS.md (two roadmaps' tasks at its end): both kept, task by task
            TODOS_FILE: lambda: _resolve_todos_conflict(root),
        }
        while rebased.returncode != 0:
            conflicted = _changed_paths(["diff", "--diff-filter=U"], root)
            # in path order; a path the replay cannot settle stops it, and the abort puts back a file already settled
            if conflicted and all(path in settlers and settlers[path]() for path in conflicted):
                rebased = _continue_rebase(root, attributes)
                continue
            reason = f"conflict in {', '.join(conflicted)}" if conflicted else _first_line(rebased.stderr or rebased.stdout)
            raise RoadmapError(f"cannot replay onto origin/{trunk}: {reason}")
    finally:
        try:
            if _rebasing(root):
                gs._git(["rebase", "--abort"], root, timeout=TRUNK_PUSH_TIMEOUT_S)
        finally:
            attributes.unlink(missing_ok=True)
    return len(commits)


LOG_HEADING = "## Log"


def _stage_text(root: Path, stage: int, path: str) -> str | None:
    """The file `path` as the index's conflict stage `stage` holds it, line ends made `\\n`; None when absent."""
    proc = gs._git(["show", f":{stage}:{path}"], root)
    return proc.stdout.replace("\r\n", "\n") if proc.returncode == 0 else None


def _split_log(text: str) -> tuple[str, list[str]] | None:
    """A state file's text before its `## Log` line, and the Log's lines; None without that line."""
    lines = text.split("\n")
    if LOG_HEADING not in lines:
        return None
    at = lines.index(LOG_HEADING)
    return "\n".join(lines[:at]) + "\n", _raw_log_lines("\n".join(lines[at + 1:]))


def _merge_above_log(root: Path, base: str, ours: str, theirs: str, union: bool = False) -> str | None:
    """`git merge-file` of three texts (the text above a state file's Log, `CLAUDE.md` outside its Roadmap sessions
    section, or `TODOS.md` a task to a line, with `union`: both sides' lines of a conflict kept, ours first): the
    merged text, or None on a conflict or a failure."""
    with tempfile.TemporaryDirectory(prefix="roadmap-merge-") as folder:
        paths = []
        for name, text in (("ours", ours), ("base", base), ("theirs", theirs)):
            path = Path(folder) / name
            _write_text(path, text, "\n")
            paths.append(str(path))
        merged = gs._git(["merge-file", "-p", *(["--union"] if union else []), *paths], root)
    return merged.stdout if merged.returncode == 0 else None


def _keep_takers_values(text: str, replayed: str, path: str) -> str:
    """The merged state file `text` with the taker's machine values put back from `replayed`, the replayed takeover
    commit's copy: each `MACHINE_HEADER_KEYS` value and, in each slice row that copy has, each
    `MACHINE_SLICE_COLUMNS` cell. A row it lacks (the old machine added the slice) gets empty ones. A pause in a
    `blocked` cell that copy's row does not hold becomes that row's cell (empty for a row it lacks): a pause waits
    for a lead of the old machine. A go whose last go line says on, a stale one included, is switched off
    (`go_off`), as the takeover does: the old machine switched it on for its own run, and a stale one would come on
    when the roadmap enters its section. Everything else stays as merged. `text` itself when nothing differs."""
    merged, mine = parse_state(text, path), parse_state(replayed, path)
    rows = {row["id"]: row for row in mine.slices}
    changed = False
    for key in MACHINE_HEADER_KEYS:
        if key in merged.header and merged.header[key] != mine.header.get(key, ""):
            merged.header[key], changed = mine.header.get(key, ""), True
    for row in merged.slices:
        own = rows.get(row["id"])
        for column in MACHINE_SLICE_COLUMNS:
            value = own[column] if own is not None else ""
            if row[column] != value:
                row[column], changed = value, True
        blocked = own["blocked"] if own is not None else ""
        if pause_of(row["blocked"]) is not None and row["blocked"] != blocked:
            row["blocked"], changed = blocked, True
    if go_off(merged)["was_on"]:
        changed = True
    return render_state(merged) if changed else text


def _resolve_own_state_conflict(root: Path, path: str) -> bool:
    """A replay stopped on this roadmap's own state file `path` because both sides changed it (a takeover
    replayed over the old owner's last bookkeeping, or two sessions that wrote it): the text above `## Log` is
    merged as git merges it, and the Log is origin's side's Log (stage 2), then the lines the replayed commit
    added since the base (stage 3), in their order. When the replayed commit (stage 3) names this installation as
    owner and the copy it was made on (stage 1) names another id, it is a takeover: the taker's machine values win
    over what the merge brought from origin's side, and a go it brought, a stale one included, is switched off
    (`_keep_takers_values`). Written and staged: True. A conflict
    above the Log, a replayed Log that is not the base's followed by new lines, or a result the strict parser
    refuses is left as it stands: False, and the caller aborts the replay."""
    texts = [_stage_text(root, stage, path) for stage in (1, 2, 3)]
    if any(text is None for text in texts):
        return False
    parts = [_split_log(text) for text in texts if text is not None]
    if any(part is None for part in parts) or len(parts) != 3:
        return False
    (base_top, base_log), (up_top, up_log), (re_top, re_log) = (part for part in parts if part is not None)
    if re_log[:len(base_log)] != base_log:
        return False
    top = _merge_above_log(root, base_top, up_top, re_top)
    if top is None:
        return False
    log = [*up_log, *re_log[len(base_log):]]
    text = top + LOG_HEADING + ("\n\n" + "\n".join(log) + "\n" if log else "\n")
    base_text, replayed = texts[0] or "", texts[2] or ""
    try:
        slug = PurePosixPath(path).stem
        taker = sketch_roadmap(replayed, slug)["owner_id"]
        if taker == installation_id() and sketch_roadmap(base_text, slug)["owner_id"] != taker:
            text = _keep_takers_values(text, replayed, path)
        parse_state(text, path)
    except RoadmapError:
        return False
    _write_text(root / path, text, "\n")
    return gs._git(["add", "--", path], root).returncode == 0


def _rules_block(text: str) -> tuple[list[str], list[str], list[str], list[str]] | None:
    """`text`'s lines in four parts, for a replay: those before the Roadmap sessions section, the blank lines just
    before it, the section, and those after it. Here the section is its heading and the lines directly under it, up
    to the first blank line, the next `## ` heading or the end: what follows a blank line (the repo wiki's pointer
    block) is text outside it. None without the section."""
    span = rules_find(text)
    if span is None:
        return None
    lines = text.splitlines()
    start, end = span[0], span[0] + 1
    while end < len(lines) and lines[end].strip() and not lines[end].startswith("## "):
        end += 1
    above = start
    while above > 0 and not lines[above - 1].strip():
        above -= 1
    return lines[:above], lines[above:start], lines[start:end], lines[end:]


def _rules_lines(text: str) -> list[str] | None:
    """The lines of `text`'s Roadmap sessions section as `_rules_block` bounds it; None without the section."""
    block = _rules_block(text)
    return None if block is None else [line.rstrip() for line in block[2]]


def _rules_generated(lines: list[str]) -> bool:
    """Each line is one the rules commands write: the heading, a line of the template whatever its placeholders hold
    (a teammate's worktrees path), a roadmap line or the team line."""
    patterns = [
        "".join(".+" if part.startswith("$") else re.escape(part) for part in re.split(r"(\$[A-Za-z_]+)", raw.rstrip()))
        for raw in rules_template().splitlines()
    ]
    return all(line == RULES_HEADING or line == TEAM_RULE_LINE or _roadmap_line_slug(line) is not None
               or any(re.fullmatch(pattern, line) for pattern in patterns) for line in lines)


def _rules_home(line: str, slug: str) -> str | None:
    """The home that `line`, the roadmap line of `slug`, names, read against the line the template renders; None
    when `line` is not that line."""
    mark = f"<home {secrets.token_hex(8)}>"
    rendered = [part for part in rules_render(slug, mark).splitlines() if _roadmap_line_slug(part) == slug]
    if len(rendered) != 1 or rendered[0].count(mark) != 1:
        return None
    prefix, _, suffix = rendered[0].partition(mark)
    if not (line.startswith(prefix) and line.endswith(suffix)) or len(line) <= len(prefix) + len(suffix):
        return None
    return line[len(prefix):len(line) - len(suffix)]


def _conflict_marker_count(text: str) -> int:
    """The lines of `text` that read as a conflict marker of git's: exactly `=======`, or starting with `<<<<<<< `
    or `>>>>>>> `. A project's own text may hold them (a heading underlined with seven `=`)."""
    return sum(
        1 for line in text.split("\n")
        if line.rstrip("\r") == "=======" or line.startswith(("<<<<<<< ", ">>>>>>> "))
    )


def _resolve_rules_conflict(root: Path, slug: str) -> bool:
    """A replay stopped on `CLAUDE.md` at the root. It is settled only when the conflict is in its Roadmap sessions
    section alone, and the replayed commit did to that section what `rules install` or `rules retire` of `slug`
    does. The section ends at its first blank line (`_rules_block`). The text outside it is merged as git merges it,
    the section stood for by one line no file holds. The section is rebuilt on its own, so the rules functions never
    see the text after it: origin's side's section (stage 2), with this roadmap's line installed again
    (`rules_install`, the home read from the replayed line) or retired again (`rules_retire`), with the blank lines a
    plain `rules install` leaves around it. A base that is missing (both sides added the file) is empty text.
    Written with the file's line ends and staged: True. A conflict outside the section, a base with the section and
    origin's side without it (a person removed it: the rules commands never remove the heading), a line in either
    side's section that the rules commands do not write, a replayed section that is not what they make of the
    base's (a hand edit), or a result with more conflict-marker lines than any of the three sides holds
    (`_conflict_marker_count`) is left as it stands: False, and the caller aborts the replay."""
    texts = [_stage_text(root, stage, RULES_FILE) for stage in (1, 2, 3)]
    base, up, replayed = texts[0] or "", texts[1], texts[2]
    if up is None or replayed is None:
        return False
    if _rules_block(base) is not None and _rules_block(up) is None:  # removed by hand: the rules never remove it
        return False
    replayed_lines = _rules_lines(replayed)
    # a line the rules commands do not write, in either side's section, would be lost by the rebuild
    if replayed_lines is None or not _rules_generated(replayed_lines + (_rules_lines(up) or [])):
        return False
    own = [line for line in replayed_lines if _roadmap_line_slug(line) == slug]
    redo: Callable[[str], str]
    if len(own) == 1:
        home = _rules_home(own[0], slug)
        if home is None:
            return False
        redo = lambda text: rules_install(text, slug, home)  # noqa: E731
    elif not own and any(_roadmap_line_slug(line) == slug for line in _rules_lines(base) or []):
        redo = lambda text: rules_retire(text, slug)  # noqa: E731
    else:
        return False
    if _rules_lines(redo(base)) != replayed_lines:
        return False
    mark = f"<roadmap sessions section {secrets.token_hex(16)}>"
    if any(mark in text for text in (base, up, replayed)):
        return False
    outside = []
    for text in (base, up, replayed):
        block = _rules_block(text)
        lines = text.splitlines() if block is None else [*block[0], mark, *block[3]]
        outside.append("".join(line + "\n" for line in lines))
    merged = _merge_above_log(root, outside[0], outside[1], outside[2])
    if merged is None:
        return False
    lines = merged.split("\n")
    at = [n for n, line in enumerate(lines) if line == mark]
    up_block = _rules_block(up)
    if len(at) > 1 or (up_block is not None and len(at) != 1):
        return False
    if not at:  # no section on origin's side, nor in the merged text: `rules_install` appends it, as alone
        text = redo(merged)
    else:
        head, tail = lines[:at[0]], lines[at[0] + 1:]
        while head and not head[-1].strip():
            head.pop()
        section = redo("" if up_block is None else "".join(line + "\n" for line in up_block[2])).splitlines()
        # the blank lines above as origin's side has them (one when it had no section), and one below before text
        gap = up_block[1] if up_block is not None else [""]
        above = gap if head and section else []
        below = [""] if section and tail and tail[0].strip() else []
        text = "\n".join(head + above + section + below + tail).rstrip("\n") + "\n"
    final = [line for line in _rules_lines(text) or [] if _roadmap_line_slug(line) == slug]
    if final != own:
        return False
    if _conflict_marker_count(text) > max(_conflict_marker_count(side) for side in (base, up, replayed)):
        return False
    _, newline = _read_text_keep_newline(root / RULES_FILE)
    _write_text(root / RULES_FILE, text, newline)
    return gs._git(["add", "--", RULES_FILE], root).returncode == 0


def _todos_units(text: str, mark: str) -> str:
    """`text` a task to a line, for `git merge-file`: each line that is neither indented nor blank (a task, a heading)
    with the blank lines above it and the indented lines under it, joined by `mark`. Blank lines at the end are one
    line of their own."""
    units: list[str] = []
    blank: list[str] = []
    lines = text.split("\n")
    if lines[-1] == "":
        lines.pop()
    for line in lines:
        if not line.strip():
            blank.append(line)
        elif line[:1] in (" ", "\t") and units:
            units[-1], blank = mark.join([units[-1], *blank, line]), []
        else:
            units.append(mark.join([*blank, line]))
            blank = []
    if blank:
        units.append(mark.join(blank))
    return "".join(unit + "\n" for unit in units)


def _resolve_todos_conflict(root: Path) -> bool:
    """A replay stopped on `TODOS.md` because both sides changed the same place in it (two roadmaps' `todo sync` or
    `todo add` at its end). Merged as git's union merge would, origin's side (stage 2) before the replayed commit
    (stage 3), but a task at a time (`_todos_units`): a task keeps the indented lines under it even when both sides
    added the same last line or the same run of lines. A task that both sides changed, or that one side changed right
    next to the other side's new lines (a tick on the file's last task), is kept in both versions, as git's union
    merge kept both versions of a line. A base that is missing (both sides added the file) is empty text. Written
    with the file's line ends and staged: True. A side that deleted the file, or a file that is not UTF-8, is left as
    it stands: False, and the caller aborts the replay."""
    texts = [_stage_text(root, stage, TODOS_FILE) for stage in (1, 2, 3)]
    base, up, replayed = texts[0] or "", texts[1], texts[2]
    if up is None or replayed is None:
        return False
    mark = f"<todos line {secrets.token_hex(16)}>"
    if any(mark in text for text in (base, up, replayed)):
        return False
    merged = _merge_above_log(root, *(_todos_units(text, mark) for text in (base, up, replayed)), union=True)
    if merged is None:
        return False
    try:
        _, newline = _read_text_keep_newline(root / TODOS_FILE)
    except UnicodeDecodeError:
        return False
    _write_text(root / TODOS_FILE, merged.replace(mark, "\n"), newline)
    return gs._git(["add", "--", TODOS_FILE], root).returncode == 0


def _continue_rebase(root: Path, attributes: Path) -> subprocess.CompletedProcess[str]:
    """`git rebase --continue` after `_replay` settled each conflicted path, with the replay's union attributes and
    the replayed commit's own message (no editor)."""
    return gs._git(
        ["-c", f"core.attributesFile={attributes.as_posix()}", "-c", "core.editor=true", "rebase", "--continue"],
        root, timeout=TRUNK_PUSH_TIMEOUT_S,
    )


def _rebase_trunk(root: Path, trunk: str, attributes: Path) -> subprocess.CompletedProcess[str]:
    """The script's one rebase: the trunk's own unpushed commits onto `origin/<trunk>`. Never a slice branch."""
    return gs._git(
        ["-c", f"core.attributesFile={attributes.as_posix()}", "rebase", "--autostash", f"origin/{trunk}"],
        root, timeout=TRUNK_PUSH_TIMEOUT_S,
    )


def trunk_push(root: Path, trunk: str, slug: str) -> dict[str, Any]:
    """Push the trunk's unpushed commits from home (`root`), never forced. Refused before any push when an
    unpushed commit changes another roadmap's state file. When origin rejects the push (another machine
    pushed first), the unpushed commits are replayed onto `origin/<trunk>` (`_replay`) and pushed again,
    `PUSH_ATTEMPTS` pushes at most; a refusal while origin did not move fails at once with git's reason.
    The replay settles three conflicts itself: Log lines both sides added to this roadmap's state file, two
    changes of the Roadmap sessions section of `CLAUDE.md`, where both roadmaps' lines are kept, and tasks both
    sides added at one place in `TODOS.md`, each kept with its own indented lines. A takeover
    replayed over a change the old machine pushed in between keeps none of that machine's values: the taker's
    worktrees, ports, lead ids, board and integration worktree stand, a pause of the old machine goes, and a
    standing go it switched on is switched off again. Any
    other conflict stops it, with the checkout as it was.
    `replayed` is the number of commits rebased before the push that landed; `recompile` is always False (a lost wiki compile is replayed like any other commit)."""
    if not gs._ref_exists(f"refs/remotes/origin/{trunk}", root):
        raise RoadmapError(f"origin/{trunk} does not exist: push {trunk} once by hand")
    if not gs._ref_exists(f"refs/heads/{trunk}", root):
        raise RoadmapError(f"the trunk {trunk} has no local branch in home ({root.as_posix()})")
    commits = _unpushed(root, trunk)
    if not commits:
        return {"pushed": False, "replayed": 0, "recompile": False}
    for sha, subject, _parents in commits:
        other = _teammates_file_in(sha, slug, root)
        if other:
            raise RoadmapError(f"an unpushed commit changes roadmap {other}'s file: {sha[:7]} {subject}")
    replayed = 0
    path = root / STATE_DIR / f"{slug}.md"
    with state_lock(path) as held:
        for attempt in range(1, PUSH_ATTEMPTS + 1):
            pushed = _push_trunk(root, trunk)
            if pushed.returncode == 0:
                return {"pushed": True, "replayed": replayed, "recompile": False}
            if "rejected]" not in pushed.stderr:  # `[rejected]` (not a fast-forward) or `[remote rejected]`
                raise RoadmapError(f"git push origin {trunk}:{trunk} failed: {_first_line(pushed.stderr)}")
            if attempt == PUSH_ATTEMPTS:
                break
            if not held:
                raise RoadmapError(f"cannot replay onto origin/{trunk}: the state file {path.as_posix()} is busy: try again")
            replayed = _replay(root, trunk, slug, _push_reason(pushed.stderr))
    raise RoadmapError(f"origin/{trunk} keeps moving: try again")


def _script_has_find(script: str) -> bool:
    """The wiki script defines the `find` subcommand (read from its text: no subprocess)."""
    try:
        text = Path(script).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return re.search(r"add_parser\(\s*[\"']find[\"']", text) is not None


def _gates_check(state: State, payload: dict[str, Any]) -> tuple[bool, str]:
    """An open `slice` gate fails the row only when the gates hold every slice of the wave
    that could otherwise be dispatched (planned, or triaged with its dependencies in); while
    one such slice is free, the row is ok and names what the gates hold (run §15 stops only
    the slices a gate holds)."""
    rows = _wave_rows(state, payload)
    held_by: dict[str, list[str]] = {}
    for s in rows:
        if s["status"] == "merged":
            continue
        for g in state.gates:
            if g["ticked"] != "yes" and gate_enforced(g) and s["id"] in gate_blocks(g):
                held_by.setdefault(s["id"], []).append(g["id"])
    blocked = [f"{gid} blocks {sid}" for sid, gids in held_by.items() for gid in gids]
    candidates = [s["id"] for s in rows if s["status"] in ("planned", "triaged") and s.get("deps_merged", True)]
    free = [sid for sid in candidates if sid not in held_by]
    advisory = [g["id"] for g in state.gates if g["ticked"] != "yes" and g["kind"] == "advisory"]
    if not blocked:
        detail = "no open gate blocks the wave"
    elif free or not candidates:
        detail = "; ".join(blocked) + f"; free to dispatch: {', '.join(free) if free else 'none planned yet'}"
    else:
        detail = "; ".join(blocked)
    if advisory:
        detail += f" (advisory open: {', '.join(advisory)})"
    return not (blocked and candidates and not free), detail


USER_FIX_NOTES: dict[str, str] = {
    "trunk": "configure roadmap.trunk (git config roadmap.trunk <trunk>) and push the trunk",
    "home": "open the session in home, on the trunk",
    "gates": "do each gate the detail names, then /roadmap:status tick <gate>",
    "gh": "gh auth login",
    "policy": "/roadmap:manifest",
}


# --------------------------------------------------------------------------
# the compaction window: preflight's `compact window` row and its fix (step 5, task 14)
# --------------------------------------------------------------------------

COMPACT_ROW = "compact window"
COMPACT_ENV = "CLAUDE_CODE_AUTO_COMPACT_WINDOW"
COMPACT_KEY = "autoCompactWindow"
# where Claude Code reads a window in a project, in the order it gives them precedence (after the
# environment variable); the fix writes only the first, which git is told to ignore
COMPACT_FILE = ".claude/settings.local.json"
COMPACT_FILES: tuple[str, ...] = (COMPACT_FILE, ".claude/settings.json")
# what Claude Code keeps free below the window: a session compacts near the window less this
COMPACT_BUFFER = 33000


def _settings_object(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    """A settings file's JSON object (a BOM is read), or None with why it is not one."""
    try:
        data = json.loads(path.read_bytes().decode("utf-8-sig"))
    except OSError as exc:
        return None, f"cannot be read ({exc.strerror or exc})"
    except ValueError:
        return None, "does not parse as JSON"
    if not isinstance(data, dict):
        return None, f"is not a JSON object (it holds a {type(data).__name__})"
    return data, None


def compact_window_set(root: Path, model: str) -> tuple[str, str] | None:
    """The window the user set for `model`, as (value as written, where), or None: the environment
    variable, then each settings file of `root` in COMPACT_FILES order, `modelSettings.<model>`
    before the top-level key within a file. An entry counts when its key's base id is the model's
    (`base_model_id`; the base key itself first); another model's entry does not count."""
    base = base_model_id(model)
    if os.environ.get(COMPACT_ENV, "") != "":
        return os.environ[COMPACT_ENV], f"the environment variable {COMPACT_ENV}"
    for rel in COMPACT_FILES:
        path = root / rel
        if not path.is_file():
            continue
        data, _ = _settings_object(path)
        if data is None:
            continue
        per_model = data.get("modelSettings")
        if not isinstance(per_model, dict):
            per_model = {}
        keys = [k for k in per_model if isinstance(k, str) and base_model_id(k) == base]
        for key in sorted(keys, key=lambda k: k != base):
            entry = per_model[key]
            if isinstance(entry, dict) and COMPACT_KEY in entry:
                return json.dumps(entry[COMPACT_KEY]), f"{rel} (modelSettings.{key}.{COMPACT_KEY})"
        if COMPACT_KEY in data:
            return json.dumps(data[COMPACT_KEY]), f"{rel} ({COMPACT_KEY})"
    return None


def compact_window_unsafe(root: Path, model: str) -> str | None:
    """Why `<root>/.claude/settings.local.json` cannot take the window for `model` safely, or None:
    the path or its folder is a link or not what it should be, git tracks it, it is not a JSON
    object, `modelSettings` or the model's entry is not an object, or it cannot be written."""
    path = root / COMPACT_FILE
    folder = path.parent
    if folder.is_symlink():
        return f"{folder.name} is a symbolic link"
    if folder.exists() and not folder.is_dir():
        return f"{folder.name} is not a folder"
    if path.is_symlink():
        return "is a symbolic link"
    if path.is_dir():
        return "is a folder"
    if gs._git(["ls-files", "--error-unmatch", "--", COMPACT_FILE], root).returncode == 0:
        return "is tracked by git: a window written there would be committed"
    if not path.exists():
        return _write_probe(path)
    data, why = _settings_object(path)
    if data is None:
        return why
    per_model = data.get("modelSettings")
    if "modelSettings" in data and not isinstance(per_model, dict):
        return "holds modelSettings that is not an object"
    base = base_model_id(model)
    for key in per_model if isinstance(per_model, dict) else ():
        if isinstance(key, str) and base_model_id(key) == base and not isinstance(per_model[key], dict):
            return f"holds modelSettings.{key} that is not an object"
    return _write_probe(path)


def _write_probe(path: Path) -> str | None:
    """Why the fix could not write `path`, found by trying, or None: an existing file is opened for
    writing and closed unchanged (a read-only file, another process's lock, an ACL that denies it); then,
    as the fix writes through one, a temporary file is made and removed in the file's folder, or in the
    nearest folder that exists when that one does not yet (no folder made)."""
    try:
        if path.exists():
            with path.open("r+b"):
                pass
        folder = path.parent
        while not folder.exists() and folder != folder.parent:
            folder = folder.parent
        fd, probe = tempfile.mkstemp(prefix=".roadmap-probe.", dir=str(folder))
        os.close(fd)
        os.unlink(probe)
    except OSError as exc:
        text = (exc.strerror or str(exc)).splitlines()
        return f"cannot be written ({text[0] if text else type(exc).__name__})"
    return None


def _window_note(model: str, value: int) -> str:
    return (
        f"writes modelSettings.{model}.{COMPACT_KEY} = {value} into {COMPACT_FILE}, kept out of git:"
        f" from the next start of a session in this folder, every session on {model} compacts near"
        f" {(value - COMPACT_BUFFER) // 1000}k; agents on another model keep their window, agents on"
        f" {model} share it; compact_window=off stops this offer"
    )


def compact_window_row(root: Path, model: str) -> tuple[bool, str, dict[str, Any] | None] | None:
    """The `compact window` row for the session's `model` as (ok, detail, fix), or None when the
    option is `off` (or not valid): ok with the value and its source when the user set one; user
    when the file cannot take it safely; else ask, its fix this script's `compact-window write`."""
    value = settings.compact_window()
    if value is None:
        return None
    found = compact_window_set(root, model)
    if found is not None:
        written, where = found
        return True, f"{written} from {where}: a window you set is left as it is", None
    reason = compact_window_unsafe(root, model)
    if reason is not None:
        detail = f"{COMPACT_FILE} {reason}: nothing is written"
        note = f"{detail}; set the window yourself, or switch the offer off (compact_window=off)"
        return False, detail, make_fix("user", [], root, note)
    command = _cmd(Path(sys.executable).as_posix(), SCRIPT_PATH.as_posix(), "compact-window", "write", "--model", model)
    detail = f"no window set for {base_model_id(model)}: the fix writes {value}"
    return False, detail, make_fix("ask", [command], root, _window_note(base_model_id(model), value))


def _compact_exclude(root: Path) -> str | None:
    """Append COMPACT_FILE to the repository's `info/exclude` (the common one when `root` is a linked
    worktree) unless git ignores the file already or the line is there; the file's path when written."""
    if gs._git(["check-ignore", "-q", "--", COMPACT_FILE], root).returncode == 0:
        return None
    out = gs._git_out(["rev-parse", "--git-path", "info/exclude"], root)
    if not out:
        raise RoadmapError(f"git rev-parse --git-path info/exclude failed in {root.as_posix()}")
    exclude = Path(out) if Path(out).is_absolute() else root / out
    text = exclude.read_bytes().decode("utf-8", errors="replace") if exclude.is_file() else ""
    if any(line.strip() in (COMPACT_FILE, "/" + COMPACT_FILE) for line in text.splitlines()):
        return None
    exclude.parent.mkdir(parents=True, exist_ok=True)
    with exclude.open("ab") as fh:
        fh.write((("\n" if text and not text.endswith("\n") else "") + COMPACT_FILE + "\n").encode("utf-8"))
    return exclude.as_posix()


def compact_window_write(root: Path, model: str) -> dict[str, Any]:
    """`compact-window write --model <id>`: the option's window as `modelSettings.<id>.autoCompactWindow`
    in `<root>/.claude/settings.local.json`, every other key kept, written through a temporary file in
    the same folder and a replace; the file added to `info/exclude` first. A window already set is
    left alone; a file that cannot take it safely is not touched (RoadmapError, nothing written)."""
    value = settings.compact_window()
    if value is None:
        raise RoadmapError("compact_window is off (or not valid; /roadmap:install reports it): nothing to write")
    path = root / COMPACT_FILE
    found = compact_window_set(root, model)
    if found is not None:
        return {"path": path.as_posix(), "model": base_model_id(model), "written": False,
                "note": f"{found[0]} from {found[1]}: a window you set is left as it is"}
    reason = compact_window_unsafe(root, model)
    if reason is not None:
        raise RoadmapError(f"{COMPACT_FILE} {reason}: nothing is written")
    data: dict[str, Any] = {}
    if path.exists():
        read, why = _settings_object(path)
        if read is None:  # changed since the check above
            raise RoadmapError(f"{COMPACT_FILE} {why}: nothing is written")
        data = read
    base = base_model_id(model)
    per_model = data.setdefault("modelSettings", {})
    if not isinstance(per_model, dict) or not isinstance(per_model.setdefault(base, {}), dict):
        raise RoadmapError(f"{COMPACT_FILE} holds modelSettings that is not an object: nothing is written")
    per_model[base][COMPACT_KEY] = value
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    existed = path.exists()
    temp: str | None = None
    exclude: str | None = None
    try:
        exclude = _compact_exclude(root)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp = tempfile.mkstemp(prefix=".settings.local.", suffix=".tmp", dir=str(path.parent))
        with os.fdopen(fd, "wb") as fh:
            fh.write(text.encode("utf-8"))
        if existed:  # mkstemp makes the file 0600: keep the old file's permission bits
            try:
                os.chmod(temp, stat.S_IMODE(os.stat(path).st_mode))
            except OSError:
                pass
        os.replace(temp, path)
        temp = None
    except OSError as exc:
        kept = "; info/exclude gained a line for it, which stays and only keeps it out of git" if exclude else ""
        raise RoadmapError(f"{COMPACT_FILE} cannot be written ({exc.strerror or exc}): it is unchanged{kept}") from None
    finally:
        if temp is not None:
            try:
                os.unlink(temp)
            except OSError:
                pass
    return {"path": path.as_posix(), "model": base_model_id(model), "written": True, COMPACT_KEY: value, "exclude": exclude}


def preflight(root: Path, state: State, payload: dict[str, Any], model: str | None = None) -> dict[str, Any]:
    """Every check runs (no short-circuit) so one report lists everything to fix. Every failing
    row carries a `fix` (`make_fix`): kind auto, ask or user, the shell lines, the folder they
    run in and the one-line safety fact or warning. `model`: the id of the session's model; with
    none (a session that holds the released skill) or the option `off`, no `compact window` row."""
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str, fix: dict[str, Any] | None = None) -> None:
        row: dict[str, Any] = {"name": name, "ok": bool(ok), "detail": detail}
        if not ok:
            row["fix"] = fix or make_fix("user", [], root, USER_FIX_NOTES.get(name, detail))
        checks.append(row)

    trunk = payload["trunk"]
    add("trunk", bool(trunk) and not payload.get("trunk_missing") and bool(payload.get("trunk_ref")),
        f"trunk {trunk!r} -> {payload.get('trunk_ref')}")
    add("home", payload["home_ok"], f"home {payload['home']}, cwd {payload['cwd']}")
    branch = gs.current_branch(root) or "?"
    all_dirty = gs.dirty_paths(root)
    if branch == trunk:
        switch = None
    elif branch == "?":
        switch = make_fix("ask", [_cmd("git", "switch", trunk)], root,
                          "HEAD is detached: a commit made there stays only in the reflog after the switch")
    elif all_dirty:
        switch = make_fix("ask", [_cmd("git", "switch", trunk)], root,
                          f"dirty: {', '.join(all_dirty[:10])}: the switch carries these changes to {trunk}")
    else:
        switch = make_fix("auto", [_cmd("git", "switch", trunk)], root, _switch_note(branch, root))
    add("on_trunk", branch == trunk, f"on {branch}", switch)
    # dirty_paths already lists untracked files; the run itself edits and commits docs/roadmap
    dirty = [p for p in all_dirty if not p.startswith(STATE_DIR + "/")]
    add("clean", not dirty, "clean" if not dirty else "dirty: " + ", ".join(dirty[:10]),
        make_fix("user", [], root, f"commit or move these paths: {', '.join(dirty[:10])}") if dirty else None)
    behind, ahead = gs._origin_pair(trunk, root)
    synced = behind == 0 and ahead == 0
    add("trunk_synced", synced, f"ahead {ahead} / behind {behind} of origin/{trunk}",
        None if synced or not trunk else trunk_sync_fix(root, trunk, state.slug, branch == trunk))
    unplanned = [s["id"] for s in _wave_rows(state, payload) if s["status"] == "triaged"]
    add("wave_planned", not unplanned, "all planned" if not unplanned else "unplanned: " + ", ".join(unplanned),
        make_fix("auto", [_cmd(Path(sys.executable).as_posix(), SCRIPT_PATH.as_posix(), "set", "header", "status=planning")],
                 root, "the run spawns the missing planners (status planning)") if unplanned else None)
    gates_ok, gates_detail = _gates_check(state, payload)
    add("gates", gates_ok, gates_detail)
    add("gh", payload["gh"] == "ok", f"gh {payload['gh']}")
    policy = state.header["merge-policy"]
    add("policy", policy in ("per-slice", "integrate") and (policy == "per-slice" or state.header["integration-branch"] not in ("", "none")),
        f"{policy} / {state.header['integration-branch']}")
    wiki = payload.get("wiki") or wiki_facts(root)
    script = wiki_compile_script() if wiki["present"] else ""
    if not wiki["present"]:
        add("wiki", True, "no repo wiki")
    elif not script:
        add("wiki", False,
            f"{WIKI_DIR} present but wiki_compile.py not found (update the roadwiki plugin)",
            make_fix("user", [], root, update_fix("roadwiki", restart=False)))
    elif not _script_has_find(script):
        add("wiki", False, f"{WIKI_DIR} present, but {script} has no find subcommand",
            make_fix("user", [], root, update_fix("roadwiki", restart=False)))
    else:
        add("wiki", True, f"{WIKI_DIR} present, {wiki['raw_notes']} raw notes, script {script}")
    # a repository whose slices are all in (merged or parked) needs nothing from its home
    active = {
        s.get("repo") for s in payload["slices"]
        if s.get("repo") and is_work(s) and s["status"] not in ("merged", "parked")
    }
    for repo in payload.get("repos", []):
        if repo["name"] not in active:
            continue
        ok, detail, fix = repo_preflight(repo, payload["gh"] == "ok")
        add(f"repo {repo['name']}", ok, detail, fix)
    window = compact_window_row(root, model) if model is not None else None
    if window is not None:
        add(COMPACT_ROW, *window)
    return {"ok": all(c["ok"] for c in checks), "checks": checks}


def repo_preflight(repo: dict[str, Any], gh_used: bool) -> tuple[bool, str, dict[str, Any] | None]:
    """One other repository's preflight row, from its `status` payload entry. Every fact is
    checked; the detail starts `trunk <name>` and names each failure with its fix. A missing
    home is not a failure: the run creates it, and gh is then asked in the repository's path.
    `gh_used`: status asked gh at all (the owning row's gh is ok). A missing home whose
    trunk is checked out in the repository's path fails: `git worktree add <home> <trunk>`
    refuses a branch checked out elsewhere.

    The fix takes the most severe kind among the row's faults (user over ask over auto): a
    home on another branch or behind origin is switched and pulled (auto on a clean tree, ask
    on a dirty one); anything else is the user's, and then no command runs at all."""
    path, trunk, home = Path(repo["path"]), repo["trunk"], repo["home"]
    kinds: list[str] = []
    commands: list[str] = []
    notes: list[str] = []
    is_git = path.is_dir() and gs._git_out(["rev-parse", "--show-toplevel"], path) is not None
    trunk_ref = repo.get("trunk_ref") or (gs.resolve_trunk_ref(trunk, path) if is_git and trunk else None)
    facts = [f"trunk {trunk or '?'} -> {trunk_ref}" if trunk_ref else f"trunk {trunk or '?'} does not resolve"]
    problems: list[str] = []
    if not is_git:
        problems.append(f"{path.as_posix()} is not a git repository: fix its Repos row path")
    elif not trunk_ref:
        problems.append(f"configure roadmap.trunk in {path.as_posix()}")
    live = live_roadmaps(path, Path(home) if home else None, trunk) if is_git else []
    problems += [f"roadmap {slug} is live in {repo['name']}: finish it or park these slices" for slug in live]
    if problems:
        kinds.append("user")
        notes += problems
    if not repo.get("home_ok"):
        checked_out = gs.current_branch(path) if is_git else None
        if trunk and checked_out == trunk:
            other = gs.detect_main_branch(path) or "main"
            problem = (
                f"home missing and {path.as_posix()} has {trunk} checked out: check out another branch there"
                f" (git checkout {other}), then run creates {home}"
            )
            problems.append(problem)
            kinds.append("user")
            notes.append(problem)
        else:
            facts.append("home missing: run creates it")
    else:
        home_path = Path(home)
        dirty = gs.dirty_paths(home_path)
        if dirty:
            problems.append(f"dirty: {', '.join(dirty[:10])}: commit or stash in {home}")
        branch = gs.current_branch(home_path) or "?"
        if branch != trunk:
            problems.append(f"home on {branch}, not {trunk}: check out {trunk} in {home}")
        behind, ahead = gs._origin_pair(trunk, home_path) if trunk_ref else (None, None)
        if behind:
            problems.append(f"behind origin/{trunk} by {behind}: git pull --ff-only in {home}")
        if ahead:
            problems.append(f"ahead of origin/{trunk} by {ahead}: push or move those commits in {home}")
            kinds.append("user")
            notes.append(f"{trunk} is ahead of origin/{trunk} by {ahead} in {home}: push or move those commits")
        if branch != trunk or behind:
            commands = ([_cmd("git", "switch", trunk)] if branch != trunk else []) + [_cmd("git", "pull", "--ff-only")]
            if dirty:
                kinds.append("ask")
                notes.append(f"dirty: {', '.join(dirty[:10])}: the switch and pull carry these changes")
            else:
                kinds.append("auto")
                notes.append(_switch_note(branch, home_path) if branch != trunk else "tree clean")
                if behind:
                    notes.append(f"behind origin/{trunk} by {behind}: a fast-forward")
        elif dirty:
            kinds.append("user")
            notes.append(f"commit or move these paths in {home}: {', '.join(dirty[:10])}")
        if not (dirty or branch != trunk or behind or ahead):
            facts.append(f"home {home} clean, on {trunk}, synced")
    gh_ok = repo.get("gh") == "ok" or (gh_used and not repo.get("home_ok") and is_git and gh_ready(path))
    if gh_ok:
        facts.append("gh ok")
    else:
        problems.append(f"gh unavailable in {home or path.as_posix()}: gh auth login there")
        kinds.append("user")
        notes.append(f"gh auth login in {home or path.as_posix()}")
    fix = None
    if problems:
        kind = _worst_kind(kinds)
        cwd = home if repo.get("home_ok") else path.as_posix()
        fix = make_fix(kind, commands, cwd, "; ".join(notes))
    return not problems, "; ".join(facts + problems), fix


def _run_fix_command(command: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    """One fix line, only when `unsafe_fix_reason` allows it: the git commands the fixes build,
    or this script's own `set header status=planning`; nothing else runs."""
    reason = unsafe_fix_reason(command)
    if reason:
        return subprocess.CompletedProcess([command], 1, "", f"refused: {reason}")
    argv = shlex.split(command)
    try:
        return gs._run(argv, cwd, timeout=300)
    except gs.GitStateError as exc:
        return subprocess.CompletedProcess(argv, 1, "", str(exc))


def apply_fixes(report: dict[str, Any], kind: str) -> dict[str, Any]:
    """Run the `kind` fixes (auto or ask; user fixes never run) of `report`'s failing rows, in
    FIX_ORDER then report order. A row stops at its first failing command. Returns the rows
    fixed (name and note) and, per failed fix, the command and the first line of its stderr."""
    if kind not in ("auto", "ask"):
        raise RoadmapError(f"--fix {kind}: auto or ask; user fixes are the user's")
    rows = [c for c in report["checks"] if not c["ok"] and c.get("fix", {}).get("kind") == kind]
    rank = {name: n for n, name in enumerate(FIX_ORDER)}
    rows.sort(key=lambda c: rank.get(c["name"], len(rank)))
    fixed: list[dict[str, str]] = []
    failed: list[dict[str, str]] = []
    for row in rows:
        fix = row["fix"]
        for command in fix["commands"]:
            proc = _run_fix_command(command, Path(fix["cwd"]))
            if proc.returncode != 0:
                lines = (proc.stderr or proc.stdout or "").strip().splitlines()
                error = lines[0] if lines else f"exit code {proc.returncode}"
                if not (proc.stderr or "").strip():  # this script's own fix prints {"error": ...}
                    try:
                        printed = json.loads(proc.stdout or "")
                    except ValueError:
                        printed = None
                    if isinstance(printed, dict) and isinstance(printed.get("error"), str):
                        error = printed["error"]
                failed.append({"name": row["name"], "command": command, "error": error})
                break
        else:
            fixed.append({"name": row["name"], "note": fix["note"]})
    return {"fixed": fixed, "failed": failed}


def _log_fixes(root: Path, slug: str, prefix: str, fixed: list[dict[str, str]]) -> None:
    """One Log line per fixed row, written to the state file as it is on disk now (a fix may
    itself have rewritten it, as `wave_planned`'s `set header` does)."""
    if not fixed:
        return
    state = load_state(root, slug)
    for item in fixed:
        append_log(state, f"{prefix} fixed: {item['name']} — {item['note']}")
    save_state(state)


# --------------------------------------------------------------------------
# release-side fixes: what /roadmap:done does about the release probe's refusals
# --------------------------------------------------------------------------


def _worktree_on(branch: str, root: Path) -> Path | None:
    for entry in gs.parse_worktrees(gs._git_out(["worktree", "list", "--porcelain"], root) or ""):
        if entry.get("branch") == branch and Path(entry["path"]).is_dir():
            return Path(entry["path"])
    return None


def probe_main_merge(root: Path, main_ref: str) -> list[str] | None:
    """Would `git merge origin/<main>` into home's checked-out trunk conflict? None when it is
    conflict-free, else the conflicted paths. Home is left exactly as it was: the probe merge is
    `--no-commit --no-ff` and always aborted; HEAD and a clean tree are checked afterwards."""
    head = gs._git_out(["rev-parse", "HEAD"], root)
    before = gs.dirty_paths(root)
    proc = gs._git(["merge", "--no-commit", "--no-ff", main_ref], root)
    conflicted: list[str] = []
    if proc.returncode != 0:
        out = gs._git_out(["diff", "--name-only", "--diff-filter=U"], root) or ""
        conflicted = [line for line in out.splitlines() if line.strip()]
        if not conflicted:
            lines = (proc.stderr or proc.stdout or "").strip().splitlines()
            conflicted = [f"(merge refused: {lines[0] if lines else 'exit ' + str(proc.returncode)})"]
    if gs._git(["rev-parse", "-q", "--verify", "MERGE_HEAD"], root).returncode == 0:
        gs._git(["merge", "--abort"], root)
    if gs._git_out(["rev-parse", "HEAD"], root) != head or gs.dirty_paths(root) != before:
        raise RoadmapError(f"the merge probe did not leave {root.as_posix()} as it found it: check it by hand")
    return conflicted or None


def release_fixes(root: Path, slug: str) -> dict[str, Any]:
    """The release probe's three refusals /roadmap:done fixes itself, as preflight rows with a
    `fix` each: `trunk_synced` (as preflight), `main_synced` (local main behind origin: a
    fast-forward where main is checked out, auto when that tree is clean) and
    `main_ahead_of_trunk` (auto when merging origin/<main> into home's trunk is conflict-free,
    probed and aborted; user with the conflicted paths otherwise). Judged as gitstate's
    `release-state` judges them, without gh."""
    fetch_origin(root)
    main = gs.detect_main_branch(root) or "main"
    trunk = gs.detect_trunk(root, main)["trunk"] or main
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str, fix: dict[str, Any] | None) -> None:
        row: dict[str, Any] = {"name": name, "ok": ok, "detail": detail}
        if not ok:
            row["fix"] = fix or make_fix("user", [], root, detail)
        checks.append(row)

    branch = gs.current_branch(root) or "?"
    trunk_ok = gs._origin_synced(trunk, root)
    behind, ahead = gs._origin_pair(trunk, root)
    add("trunk_synced", trunk_ok, f"ahead {ahead} / behind {behind} of origin/{trunk}",
        None if trunk_ok else trunk_sync_fix(root, trunk, slug, branch == trunk))
    main_ok = gs._origin_synced(main, root)
    m_behind, m_ahead = gs._origin_pair(main, root)
    main_fix = None
    if not main_ok:
        holder = _worktree_on(main, root)
        if not gs._ref_exists(f"refs/remotes/origin/{main}", root):
            main_fix = make_fix("user", [], root, f"origin/{main} does not exist")
        elif m_ahead:
            main_fix = make_fix("user", [], holder or root, f"local {main} has {m_ahead} commits origin/{main} lacks: push or move them")
        elif holder is None:
            main_fix = make_fix("auto", [_cmd("git", "fetch", "origin", f"{main}:{main}")], root,
                                f"local {main} behind origin/{main} by {m_behind} and checked out nowhere: a fast-forward")
        else:
            dirty = gs.dirty_paths(holder)
            note = f"{main} checkout {holder.as_posix()} behind origin/{main} by {m_behind}"
            main_fix = make_fix(
                "ask" if dirty else "auto", [_cmd("git", "pull", "--ff-only")], holder,
                f"{note}; dirty: {', '.join(dirty[:10])}" if dirty else f"{note}; tree clean: a fast-forward",
            )
    add("main_synced", main_ok, f"ahead {m_ahead} / behind {m_behind} of origin/{main}", main_fix)
    main_ref, trunk_ref = f"refs/remotes/origin/{main}", f"refs/remotes/origin/{trunk}"
    lead = 0
    if trunk != main and gs._ref_exists(main_ref, root) and gs._ref_exists(trunk_ref, root):
        lead, _ = gs._left_right(["rev-list", "--left-right", "--count", f"{main_ref}...{trunk_ref}"], root)
    merge_fix = None
    if lead:
        dirty = gs.dirty_paths(root)
        if branch != trunk or dirty:
            merge_fix = make_fix("user", [], root, f"origin/{main} has {lead} commits {trunk} lacks; home must be on {trunk} and clean to merge them")
        else:
            conflicted = probe_main_merge(root, f"origin/{main}")
            if conflicted:
                merge_fix = make_fix("user", [], root, f"merging origin/{main} into {trunk} conflicts: {', '.join(conflicted[:10])}")
            else:
                # auto only on a synced trunk: the push would otherwise also send commits that
                # wait for the user's yes on the trunk_synced row
                note = f"origin/{main} has {lead} commits {trunk} lacks; the merge is conflict-free"
                if not trunk_ok:
                    note += f"; {trunk} is not synced with origin/{trunk} (ahead {ahead} / behind {behind}): the push sends its unpushed commits too"
                merge_fix = make_fix(
                    "auto" if trunk_ok else "ask",
                    [_cmd("git", "merge", "--no-ff", "-m", f"Merge {main} into {trunk}", f"origin/{main}"),
                     _cmd("git", "push", "origin", f"{trunk}:{trunk}")],
                    root, note,
                )
    add("main_ahead_of_trunk", not lead, f"origin/{main} ahead of origin/{trunk} by {lead}", merge_fix)
    return {"ok": all(c["ok"] for c in checks), "checks": checks, "trunk": trunk, "main_branch": main}


def release_pending_facts(root: Path, status: str) -> dict[str, Any]:
    """`released` while origin/<main>..origin/<trunk> is not empty: the close commit is pushed
    but the release merge has not happened. Never true when the trunk is main."""
    facts = {"release_pending": False, "release_pending_commits": 0}
    if status != "released":
        return facts
    try:
        main = gs.detect_main_branch(root) or "main"
        trunk = gs.detect_trunk(root, main)["trunk"]
    except gs.GitStateError:
        return facts
    main_ref, trunk_ref = f"refs/remotes/origin/{main}", f"refs/remotes/origin/{trunk}"
    if not trunk or trunk == main or not (gs._ref_exists(main_ref, root) and gs._ref_exists(trunk_ref, root)):
        return facts
    out = gs._git_out(["rev-list", "--count", f"{main_ref}..{trunk_ref}"], root)
    count = int(out) if out and out.isdigit() else 0
    return {"release_pending": count > 0, "release_pending_commits": count}


def _user_held_gates(state: State, statuses: dict[str, str]) -> list[tuple[dict[str, str], list[str], str, str]]:
    """Open `slice` gates only the user can close: not a `<KEY> in .env` gate (auto-tick owns
    it), holding at least one slice not yet merged or parked; with what they hold and their
    readiness (state, waits_for)."""
    readiness = gate_states(state, {sid for sid, s in statuses.items() if s == "merged"})
    out: list[tuple[dict[str, str], list[str], str, str]] = []
    for g in state.gates:
        if g["ticked"] == "yes" or not gate_enforced(g) or ENV_GATE_RE.match(g["done-when"]):
            continue
        holds = [sid for sid in gate_blocks(g) if sid in statuses and statuses[sid] not in ("merged", "parked")]
        if holds:
            out.append((g, holds, *readiness[g["id"]]))
    return out


def waiting_on_user(state: State, statuses: dict[str, str]) -> list[dict[str, str]]:
    """The `ready` gates of `_user_held_gates`. The run prints one block each at quiescence;
    the reply `done <id>` ticks it."""
    links = look_at_links(state)
    return [
        {"id": g["id"], "done_when": g["done-when"], "holds": ", ".join(holds), "reply": f"done {g['id']}",
         "look_at": look_at_text(g, links.get(g["id"], ""), readiness, look_at_home(state, g, state.header["home"]))}
        for g, holds, readiness, _ in _user_held_gates(state, statuses) if readiness == "ready"
    ]


def waiting_later(state: State, statuses: dict[str, str]) -> list[dict[str, str]]:
    """The `waiting` gates of `_user_held_gates`, each with what it waits for: quiescence names
    them in one line, after the ready ones."""
    return [
        {"id": g["id"], "title": g["title"], "waits_for": waits_for, "holds": ", ".join(holds)}
        for g, holds, readiness, waits_for in _user_held_gates(state, statuses) if readiness == "waiting"
    ]


def _dependency_order(state: State) -> list[str]:
    """The manifest's Dependency table order; a slice added after the manifest ran follows in
    dependency order, and without a table the whole order comes from topo_order."""
    rows = [line for line in state.sections.get("Dependency table", "").splitlines() if line.startswith("| ") and not line.startswith("| id ")]
    order: list[tuple[int, str]] = []
    for line in rows:
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) == 3 and cells[2].isdigit():
            order.append((int(cells[2]), cells[0]))
    ranked = [sid for _, sid in sorted(order)]
    rest = topo_order({row["id"]: split_list(row["depends-on"]) for row in state.slices})
    return ranked + [sid for sid in rest if sid not in ranked]


def integration_branch_name(slug: str, wave: int) -> str:
    """The wave's integration branch: `feature/integrate-<slug>`, suffixed `-w<N>` from wave 2."""
    return f"feature/integrate-{slug}" + (f"-w{wave}" if wave >= 2 else "")


def integration_target(state: State, home: Path) -> dict[str, Any]:
    """Branch and worktree (POSIX) the header wave integrates on. In order: where git has the
    branch checked out (never the main checkout); the header's `integration-worktree` when it is
    this wave's folder, in either layout; else `<worktree_root>/<repo>/integrate-<slug>[-wN]`,
    the repo being the main checkout's name, so a worktree home names it the same way."""
    wave = int(state.header["wave"] or "1")
    suffix = f"-w{wave}" if wave >= 2 else ""
    branch = integration_branch_name(state.slug, wave)
    found = checked_out_worktree(home, branch)
    if found is not None:
        return {"branch": branch, "worktree": found.as_posix(), "wave": wave}
    stored = state.header["integration-worktree"]
    if stored and _integration_folder_wave(state, home, Path(stored)) == wave:
        return {"branch": branch, "worktree": stored, "wave": wave}
    worktree = repo_folder(home) / f"integrate-{state.slug}{suffix}"
    return {"branch": branch, "worktree": worktree.as_posix(), "wave": wave}


def wave_order(state: State) -> list[str]:
    """The header wave's repo slices, in the manifest's dependency order: the merge order."""
    wave = int(state.header["wave"] or "1")
    current = {row["id"] for row in state.slices if row["lane"] == "repo" and int(row["wave"] or "1") == wave}
    return [sid for sid in _dependency_order(state) if sid in current]


def integrate_order(state: State, home: Path, trunk: str) -> dict[str, Any]:
    """Where and in which order the header wave integrates: the branch and worktree of
    `integration_target` and the wave's slices in merge order. Read-only."""
    if state.header["merge-policy"] != "integrate":
        raise RoadmapError(f"merge policy is {state.header['merge-policy']}: nothing to integrate")
    target = integration_target(state, home)
    return {
        "branch": target["branch"], "worktree": target["worktree"], "order": wave_order(state),
        "trunk": trunk, "wave": target["wave"],
    }


# --------------------------------------------------------------------------
# the integration's steps: dated Log lines, one writer (`integrate step`), one reader
# --------------------------------------------------------------------------
# `integration wave <N>: started | merging <id> | merged <id> [through the cut of <slice>] |
# conflict on <id>: integrator started | checks <id> passed|failed | PR #<n> opened | slice PRs closed`, and the line
# `integrate record` writes when the integration PR has merged. `log` refuses every text that starts
# `integration `. The reader takes the lines of the header's wave since the last `tune round` line.
# The cut-carried merge was once written `<id> came in through the cut of <slice>`: still read, never written.

INTEGRATE_STEP_KINDS = (
    "started", "merging", "merged", "conflict", "checks-passed", "checks-failed", "opened", "closed",
)
_STEP_ID = r"([a-z0-9][a-z0-9-]{0,39})"
INTEGRATION_STEP_RE = re.compile(
    LOG_STAMP + r"integration wave ([1-9]\d*): (?:(started)|merging " + _STEP_ID + r"|merged " + _STEP_ID
    + r"(?: through the cut of " + _STEP_ID + r")?|" + _STEP_ID + r" came in through the cut of " + _STEP_ID
    + r"|conflict on " + _STEP_ID + r": integrator started|checks " + _STEP_ID + r" (passed|failed)(?: at ([0-9a-f]{40}))?|PR #(\d+) opened"
    + r"|(slice PRs closed))$"
)
# `checks <id> passed|failed [at <40-hex sha>]`: `integrate step` writes the integration branch's head after `at` when
# it can; the lines of step 4 and of the released version have none (history: never a bound of a search)
# the tip's verdict, written by `integrate tip` only (one regex per line family; the probe and culprit lines
# join them): `integration wave <N>: tip <sha> passed` and `... tip <sha> failed: <ids>`; `<ids>` is `(no id)` when the
# failing run yielded none. Not steps: `integration_steps` reports the last one as `tip`.
INTEGRATION_TIP_NO_ID = "(no id)"
# a tip line that could not hold every id ends ` (+<m> more)` (or is `failed: (+<m> more)` when none fit): the whole list
# is in the `## Tip failures` section (`record_tip_failures`). The marker is no id and no `(no id)`.
INTEGRATION_TIP_MORE_RE = re.compile(r"(?:^| )\(\+([1-9]\d*) more\)$")
TIP_FAILURE_LINE_RE = re.compile(r"^- ([0-9a-f]{40}) ([1-9]\d*) ([1-9]\d*) (\S.*)$")
INTEGRATION_TIP_RE = re.compile(
    LOG_STAMP + r"integration wave ([1-9]\d*): tip ([0-9a-f]{40}) (?:(passed)|failed: (\S.*))$"
)
# the search's lines, written by `integrate probe` (the culprit line also by `integrate tip`, when no probe is
# needed): `integration wave <N>: probe <id> <sha> passed|failed`; `integration wave <N>: culprit <id> <sha>` or
# `integration wave <N>: culprit fix commits <sha>`. `<sha>` is always the full id.
INTEGRATION_PROBE_RE = re.compile(
    LOG_STAMP + r"integration wave ([1-9]\d*): probe " + _STEP_ID + r" ([0-9a-f]{40}) (passed|failed)$"
)
INTEGRATION_CULPRIT_RE = re.compile(
    LOG_STAMP + r"integration wave ([1-9]\d*): culprit (?:(fix commits)|" + _STEP_ID + r") ([0-9a-f]{40})$"
)
MAX_SEARCHES = 3  # a red tip that would start the third search blocks the wave: no probe, no culprit line
INTEGRATION_LANDED_RE = re.compile(LOG_STAMP + r"integration PR #(\d+) merged (\S+) \(wave ([1-9]\d*)\)$")


def whole_text(text: str) -> str:
    """`neutralise_report_text` without the cut: an id the Log line cannot hold stays whole in the `Tip failures`
    section, and the probe judge compares ids the same way."""
    return " ".join(text.split()).replace("status=", "status =").replace("removed worktree", "removed-worktree")


def tip_failures_of(state: State) -> dict[tuple[str, int, int], list[str]]:
    """The `## Tip failures` section as `{(sha, wave, k): [id, ...]}`, in the section's order: one list per red tip
    line, `k` the line's number among the wave's red tip lines at that sha since the last `tune round`; a line that
    is not `- <40-hex sha> <wave> <k> <id>` is skipped."""
    out: dict[tuple[str, int, int], list[str]] = {}
    for line in state.sections.get("Tip failures", "").splitlines():
        found = TIP_FAILURE_LINE_RE.match(line.strip())
        if found is not None:
            out.setdefault((found.group(1), int(found.group(2)), int(found.group(3))), []).append(found.group(4))
    return out


def red_tip_counts(state: State, wave: int) -> dict[str, int]:
    """How many red tip lines of `wave` the Log holds since the last `tune round` line, per sha: the count the next
    red tip line's `k` follows (`record_tip_failures`), and the count `_read_integration` keeps while it reads."""
    counts: dict[str, int] = {}
    for line in _log_lines(state):
        if TUNE_ROUND_LOG_RE.match(line):
            counts = {}
            continue
        found = INTEGRATION_TIP_RE.match(line)
        if found is not None and int(found.group(2)) == wave and not found.group(4):
            counts[found.group(3)] = counts.get(found.group(3), 0) + 1
    return counts


def record_tip_failures(state: State, sha: str, wave: int, ids: list[str]) -> None:
    """Write `- <sha> <wave> <k> <id>` to the `Tip failures` section for each id (neutralised, never cut), `k` being the
    number the red tip line about to be written will have (call this before `append_log`). Any line of the same key
    (a left-over of an earlier `tune round`) is replaced; lists of other tip lines are never touched or merged.
    `integrate tip` is the one writer. No save."""
    items = list(dict.fromkeys(whole_text(item) for item in ids if whole_text(item)))
    k = red_tip_counts(state, wave).get(sha, 0) + 1
    prefix = f"- {sha} {wave} {k} "
    lines = [
        line for line in state.sections.get("Tip failures", "").splitlines()
        if line.strip() and not line.startswith(prefix)
    ]
    state.sections["Tip failures"] = "\n".join([*lines, *(f"{prefix}{item}" for item in items)])


def integrate_step(
    state: State, wave: str, kind: str, ident: str | None = None, via: str | None = None, pr: int | None = None,
    now: datetime | None = None, sha: str | None = None,
) -> dict[str, Any]:
    """`integrate step <N> <kind> [<id>] [--via <slice>] [--pr <n>]`: one step of the header wave's
    integration, in a fixed vocabulary: `started`; `merging <id>`; `merged <id>` (`--via <slice>` when it came
    in through that slice's cut); `conflict <id>` (the integrator started); `checks-passed <id>`,
    `checks-failed <id>`; `opened --pr <n>`; `closed` (the slice PRs were closed after the integration PR
    merged). `checks-passed` and `checks-failed` write `at <sha>` after the verdict when `sha` (the integration branch's
    full head, which the command line resolves) is given: a passed line with a sha bounds a search from below
    (`_read_integration`). Refused: any other kind, a wave that is not the header's,
    an id that is no slice of the roadmap, a missing or extra id, `--via` or `--pr`, a `sha` that is not a full id or
    that goes with another kind."""
    if kind not in INTEGRATE_STEP_KINDS:
        raise RoadmapError(f"integrate step: kind must be one of {', '.join(INTEGRATE_STEP_KINDS)}, not {kind!r}")
    if not (wave.isascii() and wave.isdigit()) or int(wave) < 1:
        raise RoadmapError(f"integrate step: the wave is a number of 1 or more, not {wave!r}")
    header_wave = int(state.header["wave"] or "1")
    if int(wave) != header_wave:
        raise RoadmapError(f"integrate step: wave {int(wave)} is not the header's wave {header_wave}")
    needs_id = kind not in ("started", "opened", "closed")
    if needs_id and not ident:
        raise RoadmapError(f"integrate step {kind} needs a slice id")
    if not needs_id and ident:
        raise RoadmapError(f"integrate step {kind} takes no slice id")
    if ident:
        slice_row(state, ident)
    if via is not None and kind != "merged":
        raise RoadmapError("--via goes with integrate step merged")
    if via is not None:
        slice_row(state, via)
    if (pr is not None) != (kind == "opened") or (pr is not None and pr < 1):
        raise RoadmapError("--pr <n> goes with integrate step opened, and only there")
    if sha is not None and (kind not in ("checks-passed", "checks-failed") or not re.fullmatch(r"[0-9a-f]{40}", sha)):
        raise RoadmapError("integrate step: a sha is a full id and goes with checks-passed and checks-failed only")
    at = f" at {sha}" if sha else ""
    n = int(wave)
    text = {
        "started": f"integration wave {n}: started",
        "merging": f"integration wave {n}: merging {ident}",
        "merged": f"integration wave {n}: merged {ident}" + (f" through the cut of {via}" if via else ""),
        "conflict": f"integration wave {n}: conflict on {ident}: integrator started",
        "checks-passed": f"integration wave {n}: checks {ident} passed{at}",
        "checks-failed": f"integration wave {n}: checks {ident} failed{at}",
        "opened": f"integration wave {n}: PR #{pr} opened",
        "closed": f"integration wave {n}: slice PRs closed",
    }[kind]
    append_log(state, text, now)
    return {"wave": n, "kind": kind, "id": ident, "via": via, "pr": pr, "log": text}


def _read_integration(state: State, target: int) -> dict[str, Any]:
    """The Log's integration lines of wave `target` since the last `tune round` line: `steps` (the step lines and
    the landed PR), `tip` (the last tip line, as `integration_steps` reports it) and `searches`, a list of
    `{tip, ids, no_id, incomplete, probes, culprit, tip_n}`. A red tip line starts a search unless it shares an id with the red tip
    line before it (two `(no id)` tips share); the probe lines after a search belong to it, and a culprit line closes
    it. `latest` is the search the last tip line started, None when that line started none (it shared an id, or
    passed). `tips` counts the wave's tip lines (`tip_n` of a search is the number of the line that started it);
    `rounds` is the integrator's rounds in the Log's order, `{tips, after_red, outcome}`: `tips` the tip lines written
    before it started, `after_red` true when a red tip line came before it, `outcome` None while it is open. A start
    line with a `cause` restarts the round it follows; a start without one begins a round. A tip's `ids` are the
    whole list of the state file's `Tip failures` section when the line ends ` (+<m> more)` and the section's list for
    that very tip line (sha, wave, number) holds the line's ids and `m` more, else the line's ids; `incomplete` (of a search, and `tip_incomplete` for
    the last tip) is true when the line ends so and the section has no such list. `bounds` are the full shas of the `checks <id> passed at <sha>` lines written after a
    resolution of `<id>` (a `conflict` step, or a `merged ... through the cut of` step, since that id's previous
    `checks` line): a merge inside a passed run is checked green. A `checks` line with no sha is history."""
    listed_failures = tip_failures_of(state)
    red_counts: dict[str, int] = {}  # the red tip lines per sha, as `red_tip_counts` counts them
    pending: set[str] = set()
    bounds: list[str] = []
    tip_incomplete = False
    integrator = f"{AGENT_PREFIXES['integrator']}{target}"
    rounds: list[dict[str, Any]] = []
    tips = 0
    red_seen = False
    steps: list[dict[str, Any]] = []
    tip: dict[str, Any] | None = None
    searches: list[dict[str, Any]] = []
    last_red: dict[str, Any] | None = None
    latest: dict[str, Any] | None = None
    for line in _log_lines(state):
        if TUNE_ROUND_LOG_RE.match(line):
            steps, tip, searches, last_red, latest = [], None, [], None, None
            rounds, tips, red_seen = [], 0, False
            pending, bounds, tip_incomplete, red_counts = set(), [], False, {}
            continue
        started = AGENT_START_LOG_RE.match(line)
        if started is not None:
            if started.group(2) == integrator:
                if started.group(5) is None or not rounds:
                    rounds.append({"tips": tips, "after_red": red_seen, "outcome": None})
                else:
                    rounds[-1]["outcome"] = None
            continue
        ended = AGENT_END_LOG_RE.match(line)
        if ended is not None:
            if ended.group(2) == integrator and rounds and rounds[-1]["outcome"] is None:
                rounds[-1]["outcome"] = ended.group(3)
            continue
        old_blocked = WAVE_BLOCKED_LOG_RE.match(line)
        if old_blocked is not None:
            if int(old_blocked.group(2)) == target and rounds and rounds[-1]["outcome"] is None:
                rounds[-1]["outcome"] = "blocked"
            continue
        tip_found = INTEGRATION_TIP_RE.match(line)
        if tip_found is not None:
            if int(tip_found.group(2)) == target:
                tips += 1
                listed = tip_found.group(5)
                no_id = listed == INTEGRATION_TIP_NO_ID
                more = INTEGRATION_TIP_MORE_RE.search(listed) if listed and not no_id else None
                shown = [] if listed is None or no_id else split_list(listed[: more.start()] if more else listed)
                full = None
                if not tip_found.group(4):
                    red_counts[tip_found.group(3)] = red_counts.get(tip_found.group(3), 0) + 1
                    full = listed_failures.get((tip_found.group(3), target, red_counts[tip_found.group(3)]))
                whole = bool(
                    more is not None and full and set(shown) <= set(full) and len(full) == len(shown) + int(more.group(1))
                )  # the section's list for this very line (`record_tip_failures` keys it by sha, wave and number)
                tip_incomplete = more is not None and not whole
                tip = {
                    "sha": tip_found.group(3), "verdict": "passed" if tip_found.group(4) else "failed",
                    "ids": list(full) if whole and full else shown, "no_id": no_id,
                }
                latest = None
                if tip["verdict"] == "failed":
                    red_seen = True
                    shares = last_red is not None and (
                        (tip["no_id"] and last_red["no_id"]) or bool(set(tip["ids"]) & set(last_red["ids"]))
                    )
                    if not shares:
                        latest = {
                            "tip": tip["sha"], "ids": tip["ids"], "no_id": tip["no_id"], "incomplete": tip_incomplete,
                            "probes": [], "culprit": None, "tip_n": tips,
                        }
                        searches.append(latest)
                    last_red = tip
            continue
        probe_found = INTEGRATION_PROBE_RE.match(line)
        if probe_found is not None:
            if int(probe_found.group(2)) == target and searches:
                searches[-1]["probes"].append(
                    {"id": probe_found.group(3), "sha": probe_found.group(4), "verdict": probe_found.group(5)}
                )
            continue
        culprit_found = INTEGRATION_CULPRIT_RE.match(line)
        if culprit_found is not None:
            if int(culprit_found.group(2)) == target and searches:
                searches[-1]["culprit"] = (
                    {"fix_commits": True, "sha": culprit_found.group(5)} if culprit_found.group(3)
                    else {"id": culprit_found.group(4), "sha": culprit_found.group(5), "carried": None}
                )
            continue
        found = INTEGRATION_STEP_RE.match(line)
        if found is not None:
            (stamp, number, started, merging, merged, via, old_id, old_via, conflict, check_id, verdict, check_sha,
             opened, closed) = found.groups()
            if int(number) != target:
                continue
            step: dict[str, Any] = {"kind": "", "id": None, "via": None, "pr": None, "stamp": _minute_iso(stamp)}
            if started:
                step["kind"] = "started"
            elif merging:
                step.update(kind="merging", id=merging)
            elif merged:
                step.update(kind="merged", id=merged, via=via)
                if via:
                    pending.add(merged)
            elif old_id:
                step.update(kind="merged", id=old_id, via=old_via)
                pending.add(old_id)
            elif conflict:
                step.update(kind="conflict", id=conflict)
                pending.add(conflict)
            elif check_id:
                step.update(kind=f"checks-{verdict}", id=check_id)
                if verdict == "passed" and check_sha and check_id in pending:
                    bounds.append(check_sha)
                if verdict == "passed":  # a failed run leaves the resolution open: only a green run ends it
                    pending.discard(check_id)
            elif closed:
                step["kind"] = "closed"
            else:
                step.update(kind="opened", pr=int(opened))
            steps.append(step)
            continue
        landed = INTEGRATION_LANDED_RE.match(line)
        if landed is not None and int(landed.group(4)) == target:
            steps.append({"kind": "landed", "id": None, "via": None, "pr": int(landed.group(2)), "stamp": _minute_iso(landed.group(1))})
    return {
        "steps": steps, "tip": tip, "searches": searches, "latest": latest, "tips": tips, "rounds": rounds,
        "bounds": bounds, "tip_incomplete": tip_incomplete,
    }


def search_payload(read: dict[str, Any]) -> dict[str, Any]:
    """The search keys of the integration payload, from `_read_integration`: `probes` (the last search's
    `{id, sha, verdict}`), `culprit` (its culprit line: `{id, sha, carried}` or `{fix_commits: true, sha}`, None
    while it has none; `carried` is None here, since it comes from git: `integrate steps` fills it) and `searches`
    (how many this wave has started, a blocked third one included) and `fixes` (the integrator's rounds started after
    the wave's first red tip line)."""
    last = read["searches"][-1] if read["searches"] else None
    return {
        "probes": list(last["probes"]) if last else [],
        "culprit": dict(last["culprit"]) if last and last["culprit"] else None,
        "searches": len(read["searches"]),
        "fixes": sum(1 for item in read["rounds"] if item["after_red"]),
    }


def integration_steps(state: State, wave: int | None = None) -> dict[str, Any] | None:
    """The header wave's integration read back from the Log, since the last `tune round` line (a round's wave
    1 is not the round before's), or None when no step of it was written. `{wave, steps: [{kind, id, via, pr,
    stamp}], current, needs_checks, started, landed, blocked, tip, probes, culprit, searches}`: `kind` is
    `started`, `merging`, `merged`, `conflict`, `checks-passed`, `checks-failed`, `opened`, `landed` (the merged
    integration PR) or `closed` (the slice PRs closed after it); `current`
    is the last step; `needs_checks` the slices whose merge needed a resolution (a `conflict` step, or a `merged`
    step with `via`) and has no `checks-passed` after it (a re-entry runs their checks, merging nothing; a clean merge
    without its own run is not listed: the tip run covers it); `blocked` is true while the wave's integrator ended
    `blocked`. `tip` is the wave's last tip line (`integrate tip`) since that round line, as `{sha, verdict,
    ids, no_id}`: `verdict` is `passed` or `failed`; `ids` the failing ids (a list, `[]` when passed or when the
    run yielded none); `no_id` true only for a failed tip written `(no id)`; None when no tip line was written.
    `probes`, `culprit`, `searches` and `fixes` are the search's (`search_payload`). Tip, probe and culprit lines are no
    steps (`steps` and `current` never hold one): with no step line the result is None, whatever else was written."""
    target = int(state.header["wave"] or "1") if wave is None else wave
    read = _read_integration(state, target)
    steps = read["steps"]
    if not steps:
        return None
    resolved: dict[str, int] = {}
    last_passed: dict[str, int] = {}
    for index, step in enumerate(steps):
        if step["kind"] == "conflict" or (step["kind"] == "merged" and step["via"]):
            resolved[step["id"]] = index
        elif step["kind"] == "checks-passed":
            last_passed[step["id"]] = index
    record = agent_records(state).get(f"{AGENT_PREFIXES['integrator']}{target}")
    return {
        "wave": target, "steps": steps, "current": steps[-1],
        "needs_checks": [sid for sid, at in resolved.items() if last_passed.get(sid, -1) < at],
        "started": any(step["kind"] == "started" for step in steps),
        "landed": next((step["pr"] for step in reversed(steps) if step["kind"] == "landed"), None),
        "blocked": bool(record is not None and not record["open"] and record["outcome"] == "blocked"),
        "tip": read["tip"], **search_payload(read),
    }


# --------------------------------------------------------------------------
# the search: which merge turned the integration's tip red (`integrate tip`, `integrate probe`, `integrate steps`)
# --------------------------------------------------------------------------


def _branch_refs(home: Path, trunk: str) -> tuple[dict[str, str], str | None]:
    """One `for-each-ref`: every local branch's head (`{branch: sha}`) and the trunk ref a search reads against, as
    `gs.resolve_main_ref` picks it (`origin/<trunk>` when that exists, else the local `refs/heads/<trunk>`, else None)."""
    heads: dict[str, str] = {}
    remote = False
    listing = gs._git_out(
        ["for-each-ref", "--format=%(objectname) %(refname)", "refs/heads/", f"refs/remotes/origin/{trunk}"], home,
    )
    for ref_line in (listing or "").splitlines():
        sha_part, _, ref = ref_line.partition(" ")
        if ref == f"refs/remotes/origin/{trunk}":
            remote = True
        elif ref.startswith("refs/heads/"):
            heads[ref.removeprefix("refs/heads/")] = sha_part
    trunk_ref = f"origin/{trunk}" if remote else (f"refs/heads/{trunk}" if trunk in heads else None)
    return heads, trunk_ref


def _slice_merges(
    state: State, home: Path, trunk_ref: str, tip_sha: str, branch_heads: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """The candidates of a search: the merge commits on `tip_sha`'s first-parent line since its fork from
    `trunk_ref`, in order, each `{sha, id, carried}`. A merge is matched to a slice of the wave's order by its second
    parent, in this order: the slice whose branch head is that commit; the slice whose `base-sha` is it (the cut that
    carried it); else the earliest slice whose branch holds it, one with no merge yet before one with. A merge whose
    second parent is in the trunk, or fits no slice, is no candidate. A slice of the order whose branch is in
    the tip, not in the trunk and matched to no merge is named in `carried` of the first candidate that holds its head.
    Three git calls in the usual case: `rev-list --parents <tip> ^<trunk>` (the commits of the wave, with their
    parents: the first-parent line is read from it, and a commit that is not in it is in the trunk), one
    `for-each-ref` for every branch head (`_branch_refs`, given as `branch_heads` when the caller has it), and none
    for a `base-sha` that is already a full id."""
    listing = gs._git_out(["rev-list", "--parents", tip_sha, f"^{trunk_ref}"], home) or ""
    parents_of: dict[str, list[str]] = {}
    for fields in (line.split() for line in listing.splitlines()):
        if fields:
            parents_of[fields[0]] = fields[1:]
    line_shas: list[str] = []
    cursor = tip_sha
    while cursor in parents_of:
        line_shas.append(cursor)
        cursor = parents_of[cursor][0] if parents_of[cursor] else ""
    line_shas.reverse()
    order = wave_order(state)
    if branch_heads is None:
        branch_heads = _branch_refs(home, "")[0]
    heads: dict[str, str] = {}
    bases: dict[str, str] = {}
    for sid in order:
        row = slice_row(state, sid)
        head = branch_heads.get(row["branch"] or f"feature/{sid}")
        if head:
            heads[sid] = head
        if re.fullmatch(r"[0-9a-f]{40}", row["base-sha"]):
            bases[sid] = row["base-sha"]
        elif sha_ok(row["base-sha"]):  # an abbreviated id; a cell that is no commit id never reaches git
            base = gs._git_out(["rev-parse", "-q", "--verify", f"{row['base-sha']}^{{commit}}"], home)
            if base:
                bases[sid] = base
    out: list[dict[str, Any]] = []
    matched: set[str] = set()
    for sha in line_shas:
        if len(parents_of[sha]) < 2:
            continue
        second = parents_of[sha][1]
        if second not in parents_of:  # reachable from the tip, not among the wave's commits: it is in the trunk
            continue
        pick = next((sid for sid in order if heads.get(sid) == second), None)
        if pick is None:
            pick = next((sid for sid in order if bases.get(sid) == second), None)
        if pick is None:
            pool = [sid for sid in order if sid in heads and gs._is_ancestor(second, heads[sid], home)]
            pick = next((sid for sid in pool if sid not in matched), pool[0] if pool else None)
        if pick is None:
            continue
        matched.add(pick)
        out.append({"sha": sha, "id": pick, "carried": []})
    for sid in order:
        head = heads.get(sid)
        if sid in matched or head not in parents_of:  # in the tip and not in the trunk
            continue
        holder = next((cand for cand in out if gs._is_ancestor(head, cand["sha"], home)), None)
        if holder is not None:
            holder["carried"].append(sid)
    return out


def _green_through(cands: list[dict[str, Any]], bound: str, home: Path) -> int:
    """The index of the last candidate that is `bound` or an ancestor of it (-1 when none): every merge inside a
    passed run is green, whichever slice it is matched to. The candidates lie on one first-parent line, so each
    earlier one is an ancestor of a later one and the answer is found by halves."""
    low, high = 0, len(cands)  # cands[:low] are in; the answer is in [low - 1, high - 1]
    while low < high:
        mid = (low + high) // 2
        if gs._is_ancestor(cands[mid]["sha"], bound, home):
            low = mid + 1
        else:
            high = mid
    return low - 1


def integration_search(
    state: State, home: Path, trunk: str, cache: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """The wave's last search read against git, or None (policy other than `integrate`, no search, no integration
    branch, no trunk ref, a tip that is gone, no merge on the line). `{search, open, candidates, probe_at, found}`:
    `open` is true while the last tip line started the search and it has no culprit line; `probe_at` is `{id, sha}`
    for the merge to probe next, by halves, else None; `found` is the culprit the bounds name, in the culprit line's
    shape (None while a probe is due, or once the line is written). Position `n` stands for the fix commits after the
    last merge, when the tip is not that merge: they are searched first by probing the last merge. The lower bound is
    the last candidate that is an ancestor of (or is) a commit a run checked green after a resolution (`bounds` of
    `_read_integration`: `checks <id> passed at <sha>`), else the wave's baseline; green probes
    raise it, red ones lower the upper bound, which starts at the red tip. `cache` (one per command) keeps what
    git answered: the target, the trunk ref, the tip and the candidates, so a command that reads the search more than
    once asks git once."""
    if state.header["merge-policy"] != "integrate":
        return None
    cache = {} if cache is None else cache
    if "target" not in cache:
        cache["target"] = integration_target(state, home)
    target = cache["target"]
    read = _read_integration(state, target["wave"])
    if not read["searches"]:
        return None
    search = read["searches"][-1]
    if "refs" not in cache:
        cache["refs"] = _branch_refs(home, trunk)
    branch_heads, trunk_ref = cache["refs"]
    tip_sha = search["tip"]  # a full id: a tip that is gone makes `rev-list` fail, and the search has no candidates
    if target["branch"] not in branch_heads or not trunk_ref:
        return None
    if ("merges", tip_sha) not in cache:
        cache[("merges", tip_sha)] = _slice_merges(state, home, trunk_ref, tip_sha, branch_heads)
    cands = cache[("merges", tip_sha)]
    if not cands:
        return None
    n = len(cands)
    is_open = read["latest"] is search and search["culprit"] is None and len(read["searches"]) < MAX_SEARCHES
    top = n if cands[-1]["sha"] != tip_sha else n - 1
    lo = max((min(_green_through(cands, bound, home), top - 1) for bound in read["bounds"]), default=-1)
    hi = top
    for probe in search["probes"]:
        at = next((i for i, c in enumerate(cands) if c["sha"] == probe["sha"]), None)
        if at is None:
            continue
        if probe["verdict"] == "passed":
            lo = max(lo, at)
        else:
            hi = min(hi, at)
    lo = min(lo, hi - 1)
    probe_index: int | None = None
    found: dict[str, Any] | None = None
    if hi == n and lo < n - 1:
        probe_index = n - 1  # the last merge first: green there leaves the fix commits
    elif hi - lo == 1:
        found = (
            {"fix_commits": True, "sha": tip_sha} if hi == n
            else {"id": cands[hi]["id"], "sha": cands[hi]["sha"], "carried": cands[hi]["carried"]}
        )
    else:
        probe_index = lo + (hi - lo) // 2
    probe_at = {"id": cands[probe_index]["id"], "sha": cands[probe_index]["sha"]} if probe_index is not None and is_open else None
    return {
        "search": search, "open": is_open, "candidates": cands, "probe_at": probe_at,
        "found": found if is_open else None,
    }


def culprit_line(wave: int, found: dict[str, Any]) -> str:
    if found.get("fix_commits"):
        return f"integration wave {wave}: culprit fix commits {found['sha']}"
    return f"integration wave {wave}: culprit {found['id']} {found['sha']}"


def write_found_culprit(
    state: State, home: Path, trunk: str, wave: int, cache: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Write the culprit line when the open search's bounds meet, no save; returns the search read after it."""
    view = integration_search(state, home, trunk, cache)
    if view is not None and view["open"] and view["found"] is not None:
        append_log(state, culprit_line(wave, view["found"]))
        view = integration_search(state, home, trunk, cache)
    return view


def with_search_view(
    state: State, home: Path, trunk: str, payload: dict[str, Any], cache: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """`payload` (an `integration_steps`-shaped dict) with `probe_at` (None unless a search is open and a probe is
    due) and the culprit's `carried` filled in from git (the slices the culprit merge brought in with no merge of
    their own; `[]` when the merge is not on the line any more)."""
    view = integration_search(state, home, trunk, cache)
    payload["probe_at"] = view["probe_at"] if view is not None else None
    culprit = payload.get("culprit")
    if culprit is not None and "id" in culprit and view is not None:
        match = next((c for c in view["candidates"] if c["sha"] == culprit["sha"]), None)
        culprit["carried"] = match["carried"] if match is not None else []
    return payload


def _tracked_changes(worktree: Path) -> list[str]:
    """The tracked files of `worktree` with a staged or unstaged change (`git status --porcelain
    --untracked-files=no`); a status git cannot give counts as a change."""
    proc = gs._git(["status", "--porcelain", "--untracked-files=no"], worktree)
    if proc.returncode != 0:
        return ["(git status failed)"]
    paths: list[str] = []
    for line in proc.stdout.splitlines():  # never strip the payload: the leading column is significant
        if len(line) > 3:
            field = line[3:].split(" -> ", 1)[-1]
            paths.append(gs._unquote_path(field.strip()))
    return paths


def integrate_tip(state: State, root: Path, trunk: str, source: Path, exit_code: int | None) -> dict[str, Any]:
    """`integrate tip --from <file> --exit <code>`: the verdict on the one check run at the integration
    branch's head. Refused (nothing written, nothing copied): a merge policy other than `integrate`; an
    integration branch or worktree that is not there, or a worktree whose head is not that branch (detached for a
    probe); a check command that could not start. The run's failing ids split by the trunk baseline: the known
    ones go under `## Flaky`; the new ones, minus the flaky ids of every slice of the wave's order, are the red
    ids. Green (no red id, and a zero exit or only known and flaky ids) writes `tip <sha> passed` and copies
    the output to `<runfiles>/integrate-w<N>-tip.txt`; red writes `tip <sha> failed: <ids>` (`(no id)` when a
    non-zero run named none), copies nothing. `<sha>` is the branch's full id. Also refused: no exit status (a
    verdict needs it), and a change to a tracked file in the integration worktree, staged or not (a tip is judged
    only as committed; an untracked file does not count, a check run writes its own)."""
    if exit_code is None:
        raise RoadmapError("integrate tip needs --exit <code>: the verdict reads the check run's exit status; nothing was recorded")
    target = integrate_order(state, root, trunk)  # refuses a policy other than integrate
    branch, worktree, wave = target["branch"], Path(target["worktree"]), target["wave"]
    sha = gs._git_out(["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}^{{commit}}"], root)
    if not sha:
        raise RoadmapError(f"integrate tip: the integration branch {branch} does not exist; nothing was recorded")
    if not worktree.is_dir():
        raise RoadmapError(f"integrate tip: the integration worktree {worktree.as_posix()} does not exist; nothing was recorded")
    head = gs._git_out(["symbolic-ref", "--quiet", "HEAD"], worktree)
    if head != f"refs/heads/{branch}":
        raise RoadmapError(
            f"integrate tip: the integration worktree is not on {branch} (HEAD is {head or 'detached'}); check out the"
            " branch, then judge its tip; nothing was recorded"
        )
    changed = _tracked_changes(worktree)
    if changed:
        shown = ", ".join(changed[:5]) + (f" (and {len(changed) - 5} more)" if len(changed) > 5 else "")
        raise RoadmapError(
            f"integrate tip: the integration worktree has uncommitted changes to tracked files ({shown}); a tip is"
            " judged only as committed; nothing was recorded"
        )
    text = source.read_text(encoding="utf-8", errors="replace")
    not_started = check_not_started(text, exit_code)  # before any write
    if not_started:
        raise RoadmapError(not_started)
    ids = failure_ids(text)
    compared = baseline_compare(state, ids)
    flaky_ids = {item for sid in wave_order(state) for item in flaky_of(state).get(sid, [])}
    flaky = [item for item in compared["new"] if item in flaky_ids]
    red = [item for item in compared["new"] if item not in flaky_ids]
    record_flaky(state, compared["known"])
    out: Path | None = None
    if red or (exit_code is not None and exit_code != 0 and not ids):
        kept = _whole_ids(red)
        shown = ", ".join(kept)
        if len(kept) < len(red):  # the line cannot hold them all: it says how many it cut, the section has them
            shown = f"{shown} (+{len(red) - len(kept)} more)".strip()
        line = f"integration wave {wave}: tip {sha} failed: {shown or INTEGRATION_TIP_NO_ID}"
        verdict = "failed"
        record_tip_failures(state, sha, int(wave), red)
    else:
        folder = roadmap_runfiles(state, root)
        folder.mkdir(parents=True, exist_ok=True)
        out = folder / f"integrate-w{wave}-tip.txt"
        shutil.copyfile(source, out)
        line = f"integration wave {wave}: tip {sha} passed"
        verdict = "passed"
    append_log(state, line)
    cache: dict[str, Any] = {"target": target}
    if verdict == "failed":  # a search that needs no probe (a wave of one, bounds that already meet) ends here
        write_found_culprit(state, root, trunk, wave, cache)
    save_state(state)
    search = with_search_view(state, root, trunk, search_payload(_read_integration(state, wave)), cache)
    return {
        "wave": wave, "sha": sha, "verdict": verdict, "ids": red, "known": compared["known"], "flaky": flaky,
        "out": out.as_posix() if out is not None else None, "log": line,
        "probe_at": search["probe_at"], "culprit": search["culprit"],
    }


def _integration_next(
    payload: dict[str, Any], read: dict[str, Any], heads: dict[str, str], branch: str, order: list[str],
    slice_heads: dict[str, str | None], root: Path,
) -> str | None:
    """The one action the wave's integration needs next, from the Log's read and git: `blocked` (the last integrator
    round ended `blocked`; the last tip is red and started the wave's third search; or it shares an id with the red tip
    before it after two integrator rounds since the search began; or a probe is due but the red tip's list is cut and not in the
    state file), None once the slice PRs are closed, `close` (the integration PR is merged, the slice PRs are not
    closed), `integrator`
    (a round is open), `checks` (a resolved merge without its run), `merge` (a slice of the order not in the branch,
    or no branch yet), `tip` (no tip line, one not at the branch's head, or a round ended `done` after the last one),
    `land` (the last tip passed at the head), `probe` (the open search has a probe due), else `integrator`."""
    tip, rounds, searches = read["tip"], read["rounds"], read["searches"]
    red = tip is not None and tip["verdict"] == "failed"
    stuck = False
    if red and len(searches) >= MAX_SEARCHES:
        stuck = True
    elif red and read["latest"] is None and searches:  # the same ids again: rounds that ran before this tip line
        stuck = sum(1 for item in rounds if searches[-1]["tip_n"] <= item["tips"] < read["tips"]) >= 2
    if stuck or (rounds and rounds[-1]["outcome"] == "blocked"):
        return "blocked"
    if any(step["kind"] == "closed" for step in payload["steps"]):
        return None
    if any(step["kind"] == "landed" for step in payload["steps"]):
        return "close"  # the integration PR is merged: nothing else is due but closing the slice PRs
    if rounds and rounds[-1]["outcome"] is None:
        return "integrator"
    if payload["needs_checks"]:
        return "checks"
    head = heads.get(branch)
    if head is None or any(
        slice_heads[sid] is None or not gs._is_ancestor(str(slice_heads[sid]), head, root) for sid in order
    ):
        return "merge"
    if tip is None or tip["sha"] != head or any(
        item["outcome"] == "done" and item["tips"] >= read["tips"] for item in rounds
    ):
        return "tip"
    if not red:
        return "land"
    if payload["probe_at"] is None:
        return "integrator"
    return "blocked" if searches[-1]["incomplete"] else "probe"  # a cut list with no copy: no probe can be judged


def integrate_steps(state: State, root: Path, trunk: str) -> dict[str, Any]:
    """`integrate steps`, read-only: the header wave's steps, the slices whose checks must run again and the search
    (`integration_steps`), plus `probe_at` (`{id, sha}` of the merge to probe next, from git; None unless the policy is
    `integrate`, the branch is there and a search is open and due), the culprit's `carried`, `detached` (the integration
    worktree is there with no branch checked out) and `next` (`_integration_next`; None under another policy)."""
    wave = int(state.header["wave"] or "1")
    read = _read_integration(state, wave)
    payload = integration_steps(state) or {
        "wave": wave, "steps": [], "current": None, "needs_checks": [], "started": False, "landed": None,
        "blocked": False, "tip": read["tip"], **search_payload(read),
    }
    cache: dict[str, Any] = {}
    with_search_view(state, root, trunk, payload, cache)
    payload["next"], payload["detached"] = None, False
    if state.header["merge-policy"] != "integrate":
        return payload
    target = cache["target"]
    worktree = Path(target["worktree"])
    payload["detached"] = worktree.is_dir() and not gs._git_out(["symbolic-ref", "--quiet", "HEAD"], worktree)
    if "refs" not in cache:
        cache["refs"] = _branch_refs(root, trunk)
    heads = cache["refs"][0]
    order = wave_order(state)
    slice_heads = {sid: heads.get(slice_row(state, sid)["branch"] or f"feature/{sid}") for sid in order}
    payload["next"] = _integration_next(payload, read, heads, target["branch"], order, slice_heads, root)
    return payload


def integrate_problem(state: State, root: Path, trunk: str, to: Path) -> dict[str, Any]:
    """`integrate problem --to <file>`: the problem file the integrator's kickoff takes (`kickoff integrator
    --problem-from`), written as markdown (the folder is made). Refused, writing nothing: a merge policy other than
    `integrate`; a last tip line that is not red. It holds the red tip's sha and every failing id (the whole list of the
    `Tip failures` section; `(no id)` when the run named none; a sentence says so when the list is incomplete), the culprit (the merge's slice and sha and the slices it carried, or the fix commits `<last merge>..<tip>`;
    no culprit while the search is open or blocked), when the tip shared an id with the one before it (no new search) that
    it did, every probe of the current search with its slice, full sha and result, and the sentence that the integrator
    says so in its report when the named merge is not the cause. Returns `{to, culprit, probes}`."""
    target = integrate_order(state, root, trunk)  # refuses a policy other than integrate
    wave = target["wave"]
    read = _read_integration(state, wave)
    tip = read["tip"]
    if tip is None or tip["verdict"] != "failed":
        raise RoadmapError("integrate problem: the last tip line of the wave is not red; there is no problem to write; nothing was written")
    cache: dict[str, Any] = {"target": target}
    payload = with_search_view(state, root, trunk, search_payload(read), cache)
    view = integration_search(state, root, trunk, cache)
    culprit, probes = payload["culprit"], payload["probes"]
    shown = ", ".join(f"`{item}`" for item in tip["ids"]) or INTEGRATION_TIP_NO_ID
    lines = [
        f"# Integration problem, wave {wave}", "",
        f"The check run at the tip `{tip['sha']}` of `{target['branch']}` failed.", "",
        "## Failing tests", "",
        f"- {shown}" + (": the run exited non-zero and named no failing test" if tip["no_id"] else ""), "",
    ]
    if read["tip_incomplete"]:
        lines += ["The list above is incomplete: the tip's line in the Log says it cut some failing ids, and the state file's"
                  " `Tip failures` section has no list of them.", ""]
    shared = read["latest"] is None and bool(read["searches"])
    if shared:
        lines += ["This tip shares a failing id with the red tip before it, so it started no new search; the probes below are those"
                  " of the last search.", ""]
    lines += ["## Culprit", ""]
    if culprit is None:
        reason = (
            "the wave's third search is blocked, and no probe was made for it" if len(read["searches"]) >= MAX_SEARCHES
            else "the search has not finished"
        )
        lines.append(f"- none named: {reason}")
    elif culprit.get("fix_commits"):
        last = view["candidates"][-1]["sha"] if view is not None and view["candidates"] else None
        lines.append(
            "- the commits after the last merge, the fix commits" + (f" `{last}..{tip['sha']}`:" if last else ":")
        )
        listing = gs._git_out(["log", "--format=%H %s", f"{last}..{tip['sha']}"], root) if last else None
        lines += [f"  - {item}" for item in (listing or "").splitlines()]
    else:
        carried = culprit.get("carried") or []
        lines.append(
            f"- the merge of slice `{culprit['id']}`, commit `{culprit['sha']}`"
            + (f"; it carried the slices {', '.join(f'`{item}`' for item in carried)}" if carried else "")
        )
    lines += ["", "## Probes", ""]
    lines += [f"- `{item['id']}` `{item['sha']}` {item['verdict']}" for item in probes] or ["- none"]
    lines += [
        "", "If the named merge is not the cause, the integrator says so in its report and names the cause.", "",
    ]
    to.parent.mkdir(parents=True, exist_ok=True)
    to.write_text("\n".join(lines), encoding="utf-8")
    return {"to": to.as_posix(), "culprit": culprit, "probes": probes}


def integrate_probe(
    state: State, root: Path, trunk: str, at: str, source: Path, exit_code: int | None,
) -> dict[str, Any]:
    """`integrate probe --at <sha> --from <file> --exit <code>`: the verdict on one probe of the open search, run at
    `<sha>` (the orchestrator checked it out detached in the integration worktree). Refused, writing nothing: a merge
    policy other than `integrate`; no open search (none started, its culprit written, or the last red tip shared an
    id with the one before it); a `<sha>` that is not the full id of `probe_at` (a short id or a prefix is refused too);
    a check command that could not start. The probe is red when its run shows at least one of the red tip's ids; for a
    tip with no id, red when it exits non-zero and yields no failing id. Nothing else in the output counts (no baseline,
    no flaky rule). Writes `probe <id> <sha> passed|failed`, then the `culprit` line when the bounds meet, and saves once.
    Returns `{wave, id, sha, verdict, culprit, probe_at}`: the next merge to probe, None when the culprit is named.
    Refused too when no exit status is given."""
    if exit_code is None:
        raise RoadmapError("integrate probe needs --exit <code>: the verdict reads the check run's exit status; nothing was recorded")
    target = integrate_order(state, root, trunk)  # refuses a policy other than integrate
    wave = target["wave"]
    cache: dict[str, Any] = {"target": target}
    view = integration_search(state, root, trunk, cache)
    if view is None or not view["open"] or view["probe_at"] is None:
        raise RoadmapError("integrate probe: no search is open (no red tip to trace, or its culprit is named); nothing was recorded")
    due = view["probe_at"]
    if at != due["sha"]:
        raise RoadmapError(
            f"integrate probe: the search asked for {due['sha']} ({due['id']}), not {at}; give that full id; nothing was recorded"
        )
    search = view["search"]
    if search["incomplete"]:
        raise RoadmapError(
            f"integrate probe: the red tip's line says it cut some failing ids, and the state file has no list of them"
            f" (the `Tip failures` section has no line for {search['tip']}), so no probe can be judged; nothing was recorded"
        )
    text = source.read_text(encoding="utf-8", errors="replace")
    not_started = check_not_started(text, exit_code)  # before any write
    if not_started:
        raise RoadmapError(not_started)
    ids = {whole_text(item) for item in failure_ids(text)}
    if search["no_id"]:
        red = exit_code is not None and exit_code != 0 and not ids
    else:
        red = bool(ids & set(search["ids"]))
    verdict = "failed" if red else "passed"
    append_log(state, f"integration wave {wave}: probe {due['id']} {due['sha']} {verdict}")
    write_found_culprit(state, root, trunk, wave, cache)
    save_state(state)
    after = with_search_view(state, root, trunk, search_payload(_read_integration(state, wave)), cache)
    return {
        "wave": wave, "id": due["id"], "sha": due["sha"], "verdict": verdict,
        "culprit": after["culprit"], "probe_at": after["probe_at"],
    }


def integrate_carried(state: State, home: Path, trunk: str, slice_id: str) -> dict[str, Any]:
    """`integrate carried <id>`, read-only: the cut tips that hold `<id>`'s own work, for a conflict
    merging `<id>` into the integration branch. A cut tip is the `base-sha` of a slice that comes
    later than `<id>` in the wave's merge order (`wave_order`), when that `base-sha` is a merge
    commit: a slice from another wave is never looked at. `<id>`'s own work is a commit reachable
    from `<id>`'s branch and not from the trunk (`origin/<trunk>`, else the local trunk), nor from
    the heads of its dependency branches as they are now, nor from its own `base-sha` (what it was
    cut from); a tip that holds none of them is not offered. `tips` come in the wave's merge order, each with `slice`,
    `tip` and `whole` (true when `<id>`'s branch, as it is now, is in the tip; false when `<id>`
    gained commits after that cut)."""
    if state.header["merge-policy"] != "integrate":
        raise RoadmapError(f"merge policy is {state.header['merge-policy']}: nothing to integrate")
    order = wave_order(state)
    if slice_id not in order:
        raise RoadmapError(f"slice {slice_id} is not in the merge order of wave {int(state.header['wave'] or '1')}: {order}")
    row = slice_row(state, slice_id)
    branch = slice_git_cell(row, "branch")
    base_sha = slice_git_cell(row, "base-sha")
    trunk_ref = gs.resolve_main_ref(trunk, home)
    head = gs._git_out(["rev-parse", "-q", "--verify", f"refs/heads/{branch}^{{commit}}"], home)
    tips: list[dict[str, Any]] = []
    if head and trunk_ref:
        excluded = [f"^{trunk_ref}"]
        if base_sha and gs._git_out(["rev-parse", "-q", "--verify", f"{base_sha}^{{commit}}"], home):
            excluded.append(f"^{base_sha}")
        for dep in split_list(row["depends-on"]):
            dep_row = next((r for r in state.slices if r["id"] == dep), None)
            dep_branch = (dep_row["branch"] if dep_row else "") or f"feature/{dep}"
            if gs._git_out(["rev-parse", "-q", "--verify", f"refs/heads/{dep_branch}^{{commit}}"], home):
                excluded.append(f"^refs/heads/{dep_branch}")
        own = set((gs._git_out(["rev-list", head, *excluded], home) or "").split())
        for later in order[order.index(slice_id) + 1:]:
            tip = slice_git_cell(slice_row(state, later), "base-sha")  # a bare `rev-list` argument below
            if not tip or not gs._git_out(["rev-parse", "-q", "--verify", f"{tip}^2"], home):
                continue
            held = set((gs._git_out(["rev-list", tip, f"^{trunk_ref}"], home) or "").split())
            if own & held:
                tips.append({"slice": later, "tip": tip, "whole": gs._is_ancestor(head, tip, home)})
    return {"id": slice_id, "tips": tips}


def pr_problems(pr: Any, branch: str, trunk: str | None, expected_oid: str | None) -> list[str]:
    if pr == "unknown":
        return ["gh unavailable"]
    if not isinstance(pr, dict):
        return [f"no PR for {branch}"]
    problems: list[str] = []
    if pr.get("state") != "OPEN":
        problems.append(f"state {pr.get('state')} != OPEN")
    if pr.get("head") != branch:
        problems.append(f"head {pr.get('head')} != {branch}")
    if pr.get("base") != trunk:
        problems.append(f"base {pr.get('base')} != trunk {trunk}")
    if pr.get("cross_repo"):
        problems.append("head is in a fork, not this repository")
    if expected_oid is None:
        problems.append(f"local branch {branch} not found")
    elif pr.get("head_oid") != expected_oid:
        problems.append(f"head oid {pr.get('head_oid')} != local {branch} {expected_oid}")
    return problems


def worktree_dirty_paths(worktree: Path) -> list[str]:
    """Staged, unstaged and untracked paths in a slice worktree (`git status --porcelain
    --untracked-files=all`, path from column 4, unquoted); [] when the directory is absent."""
    if not worktree.is_dir():
        return []
    return gs.dirty_paths(worktree)


def pr_check(state: State, root: Path, slice_id: str, trunk: str | None) -> dict[str, Any]:
    """Is the PR the lead reported the one this slice owns, unchanged since a fetch that just
    succeeded? `head_oid` is what the merge binds to (`gh pr merge --match-head-commit`), so a
    push between this check and the merge makes GitHub refuse the merge."""
    row = slice_row(state, slice_id)
    branch = slice_git_cell(row, "branch")
    base_sha = slice_git_cell(row, "base-sha")
    fetched = fetch_origin(root)
    expected_oid = gs._git_out(["rev-parse", f"refs/remotes/origin/{branch}"], root) or gs._git_out(
        ["rev-parse", f"refs/heads/{branch}"], root
    )
    pr = _pr_for_branch(branch, root, _use_gh(root, True), base_sha)
    problems = [] if fetched else ["git fetch origin failed or was skipped: origin's head is not fresh"]
    problems += pr_problems(pr, branch, trunk, expected_oid)
    # Only the orchestrator writes the roadmap's state file, on the trunk (no lead, cut or merge-forward agent
    # does): a slice branch that changes it would rewrite the roadmap's own state when its PR merges. Judged on
    # the head the merge binds to, from the merge base, so the trunk's own updates of the file never count. An
    # other-repo slice's repository holds no state file of this roadmap. Case-blind: on Windows and macOS a
    # `Docs/Roadmap/<slug>.md` lands on the same file when checked out.
    trunk_ref = gs.resolve_main_ref(trunk, root) if trunk else None
    if expected_oid and trunk_ref and not slice_repo(row):
        own = [f":(icase){STATE_DIR}/*.md"]  # every roadmap's state file (a teammate's too) and its .you.md
        diff = gs._git(["diff", "--name-only", "--no-renames", f"{trunk_ref}...{expected_oid}", "--", *own], root)
        if diff.returncode != 0:
            problems.append(f"cannot compare {branch} with {trunk_ref}: {(diff.stderr or '').strip()[:200]}")
        elif diff.stdout.strip():
            problems.append(f"the branch changes the roadmap's state file: {', '.join(diff.stdout.split())}")
    # work the lead left uncommitted is not in the PR; an empty worktree cell is no worktree
    dirty = worktree_dirty_paths(Path(row["worktree"])) if row["worktree"] else []
    if dirty:
        problems.append(f"worktree dirty: {', '.join(dirty[:10])}")
    record = pr if isinstance(pr, dict) else {}
    return {
        "ok": not problems, "number": record.get("number"), "url": record.get("url"),
        "head_oid": record.get("head_oid"), "problems": problems, "dirty_paths": dirty,
    }


def last_built_oid(state: State, slice_id: str) -> str | None:
    """The sha of the last strict `built <id> at <40 hex>` line of the Log for this slice, else None.
    Free text never counts: `log` refuses a text that starts `built `, and the pattern is anchored."""
    found: str | None = None
    for line in state.sections.get("Log", "").splitlines():
        match = BUILT_LOG_RE.match(line)
        if match is not None and match.group(2) == slice_id:
            found = match.group(3)
    return found


def slice_built(state: State, root: Path, row: dict[str, str]) -> bool:
    """Does this slice count as built for early planning? Reads the Log and local git only (no fetch, no gh).
    True when the slice is merged by the git rule (`branch_merged`, under either policy), or, under
    `integrate`, when its last `built` line names the current local head of its branch and its worktree is
    clean. `root` is any checkout of the roadmap's home repository."""
    try:
        run_root, _trunk, trunk_ref = slice_root(state, root, row["id"])
    except RoadmapError:
        return False
    if not run_root.is_dir():
        return False
    branch = row["branch"] or f"feature/{row['id']}"
    if trunk_ref and branch_merged(branch, row["base-sha"], trunk_ref, run_root):
        return True
    if state.header["merge-policy"] != "integrate":
        return False
    logged = last_built_oid(state, row["id"])
    if logged is None or gs._git_out(["rev-parse", f"refs/heads/{branch}"], run_root) != logged:
        return False
    if not row["worktree"] or not Path(row["worktree"]).is_dir():
        return False
    return not worktree_dirty_paths(Path(row["worktree"]))


def built(state: State, root: Path, slice_id: str, trunk: str | None) -> dict[str, Any]:
    """`built <id>`: under `integrate`, run `pr_check` and, on `ok: true` with the local branch at the PR's
    head, write `built <id> at <head oid>` to the Log (the caller saves the state). Any other result is a
    refusal that writes nothing."""
    if state.header["merge-policy"] != "integrate":
        raise RoadmapError(f"built {slice_id}: merge-policy is {state.header['merge-policy']}; only `integrate` uses it (per-slice: merged is built)")
    row = slice_row(state, slice_id)
    branch = row["branch"] or f"feature/{slice_id}"
    result = pr_check(state, root, slice_id, trunk)
    if not result["ok"]:
        raise RoadmapError(f"built {slice_id}: pr-check refuses: {'; '.join(result['problems'])}")
    head = str(result["head_oid"] or "")
    local = gs._git_out(["rev-parse", f"refs/heads/{branch}"], root)
    if not re.fullmatch(r"[0-9a-f]{40}", head) or local != head:
        raise RoadmapError(f"built {slice_id}: the PR head {head or 'unknown'} is not the local {branch} ({local or 'not found'}); push it first")
    line = f"built {slice_id} at {head}"
    append_log(state, line)
    return {**result, "line": line}


def _remove_worktree(path: str, root: Path) -> str | None:
    """`git worktree remove <path>`, retried once with core.longpaths when Windows refuses a
    long path. Never `--force`, never `prune`. None on success, else git's first stderr line."""
    proc = gs._git(["worktree", "remove", path], root)
    if proc.returncode != 0 and "Filename too long" in (proc.stderr or ""):
        proc = gs._git(["-c", "core.longpaths=true", "worktree", "remove", path], root)
    if proc.returncode == 0:
        return None
    lines = (proc.stderr or "").strip().splitlines()
    return lines[0] if lines else f"exit code {proc.returncode}"


# --------------------------------------------------------------------------
# worktree removal: the processes that hold a worktree, and the folder git leaves behind
# --------------------------------------------------------------------------

# images a slice's build or test run starts; a process whose command line names the worktree
# and whose image is one of these is stopped before the removal
STOP_TOOLS = frozenset({"node", "npm", "npx", "vite", "vitest", "esbuild", "python", "python3", "pythonw", "py", "pytest"})
# a browser is stopped only when it runs `--headless` and names the worktree or descends from a
# stopped tool: a headless browser a test runner started
HEADLESS_BROWSERS = frozenset({"chrome", "chromium", "chromium-browser", "chrome-headless-shell", "headless_shell", "msedge", "firefox"})
# never stopped, whatever they hold or listen on: editors, shells, terminals, claude, the file
# explorers, and the operating system's and container runtime's own processes
NEVER_STOP = frozenset({
    "code", "code-insiders", "cursor", "windsurf", "zed", "devenv", "idea", "idea64", "pycharm", "pycharm64",
    "webstorm", "webstorm64", "sublime_text", "subl", "notepad", "notepad++", "vim", "nvim", "vi", "emacs", "nano",
    "cmd", "powershell", "pwsh", "bash", "sh", "zsh", "fish", "dash", "ksh", "csh", "tcsh", "git-bash", "mintty",
    "windowsterminal", "wt", "openconsole", "conhost", "conemu", "conemu64", "alacritty", "wezterm", "wezterm-gui",
    "kitty", "iterm2", "terminal", "gnome-terminal", "gnome-terminal-server", "konsole", "tmux", "screen",
    "claude", "explorer", "finder",
    "system", "idle", "registry", "smss", "csrss", "wininit", "winlogon", "services", "lsass", "svchost",
    "launchd", "systemd", "init", "docker", "dockerd", "docker-proxy", "com.docker.backend", "vpnkit",
    "wsl", "wslhost", "wslrelay", "vmmem", "vmmemwsl",
})
LEFTOVER_TRIES = 3
LEFTOVER_PAUSE = 2.0  # seconds between two tries at a leftover folder
STOP_SETTLE = 1.0  # seconds for a stopped process to let go of its files
FILETIME_EPOCH_OFFSET_S = 11_644_473_600  # seconds from 1601-01-01 (a Windows FILETIME) to 1970-01-01
PS_LSTART_FORMAT = "%a %b %d %H:%M:%S %Y"  # `ps -o lstart=` under LC_TIME=C: `Sun Nov 29 10:00:05 2026`
START_TOLERANCE_S = 2  # seconds: old procps derives a start from the boot time and can move it by one between two calls


@dataclass
class ProcessInfo:
    pid: int
    ppid: int
    name: str  # image name, lower case, without `.exe`
    cmdline: str
    started: float | None = None  # seconds since the Unix epoch; None where it cannot be read


@dataclass
class ProcessSnapshot:
    processes: dict[int, ProcessInfo]
    listeners: dict[int, list[int]] = field(default_factory=dict)  # port -> listening pids


def _image_name(raw: str) -> str:
    name = raw.strip().strip('"').replace("\\", "/").rsplit("/", 1)[-1].lower()
    return name[:-4] if name.endswith(".exe") else name


def is_claude_code(info: ProcessInfo) -> bool:
    """A Claude Code process: the native image `claude`, or `node` running the npm package (a
    command line that holds `claude-code`; that install form was not observed on the build
    machine, which runs the native one). Anything else is not one."""
    return info.name == "claude" or (info.name == "node" and "claude-code" in info.cmdline.lower())


def _is_stop_tool(name: str) -> bool:
    return name in STOP_TOOLS or re.fullmatch(r"python\d+(\.\d+)?w?", name) is not None


def _hidden_console() -> dict[str, Any]:
    """Popen options that open no console window on Windows (the board's flag)."""
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}


def _windows_snapshot(ports: set[int]) -> ProcessSnapshot | None:
    """One PowerShell call: every process's pid, parent, image, command line and start time (CIM),
    and the owners of the listening sockets on `ports` (Get-NetTCPConnection)."""
    port_list = ",".join(str(p) for p in sorted(ports))
    # the start time as a FILETIME (100 ns since 1601, UTC): a raw CreationDate through
    # ConvertTo-Json of PowerShell 5.1 is a `\/Date(ms)\/` string; a process without one gives null
    script = (
        "$ErrorActionPreference='SilentlyContinue';"
        "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
        "$p=@(Get-CimInstance Win32_Process | ForEach-Object {$c=$_.CreationDate;@{pid=[int]$_.ProcessId;"
        "ppid=[int]$_.ParentProcessId;name=[string]$_.Name;cmd=[string]$_.CommandLine;"
        "started=$(if($c){[long]$c.ToUniversalTime().ToFileTimeUtc()}else{$null})}});"
        f"$l=@(foreach($port in @({port_list})){{Get-NetTCPConnection -State Listen -LocalPort $port |"
        " ForEach-Object {@{port=[int]$port;pid=[int]$_.OwningProcess}}});"
        "ConvertTo-Json -InputObject @{processes=$p;listeners=$l} -Compress -Depth 4"
    )
    proc = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=60,
        **_hidden_console(),
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    data = json.loads(proc.stdout.lstrip("﻿"))

    def rows(value: Any) -> list[dict[str, Any]]:
        items = value if isinstance(value, list) else [value] if isinstance(value, dict) else []
        return [item for item in items if isinstance(item, dict)]
    def started(value: Any) -> float | None:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
            return None
        return value / 1e7 - FILETIME_EPOCH_OFFSET_S

    processes = {
        int(item["pid"]): ProcessInfo(
            int(item["pid"]), int(item["ppid"]), _image_name(str(item["name"] or "")), str(item["cmd"] or ""),
            started(item.get("started")),
        )
        for item in rows(data.get("processes"))
    }
    listeners: dict[int, list[int]] = {}
    for item in rows(data.get("listeners")):
        listeners.setdefault(int(item["port"]), []).append(int(item["pid"]))
    return ProcessSnapshot(processes, listeners) if processes else None


def _ps_start_line(line: str) -> tuple[int, float] | None:
    """One line of `ps -A -o pid= -o lstart=`: the pid and its start (seconds since the epoch;
    `lstart` is five words, `Sun Nov 29 10:00:05 2026`, local time), or None when the line holds
    no pid or its date does not parse (another locale, another number of words)."""
    parts = line.split(None, 1)
    if len(parts) != 2 or not parts[0].isdigit():
        return None
    try:
        return int(parts[0]), time.mktime(time.strptime(" ".join(parts[1].split()), PS_LSTART_FORMAT))
    except (ValueError, OverflowError):
        return None


def _ps_start_times() -> dict[int, float]:
    """The start time of each process, from a call of its own: a date that does not parse, or a
    failed call, gives no start time, and never touches the command lines of the first call."""
    # lstart under LC_TIME=C (English day and month names), every other variable left as it is.
    # A user's own LC_ALL wins over LC_TIME: the date is then not English, does not parse, and
    # there is no identity (accepted).
    try:
        proc = subprocess.run(
            ["ps", "-A", "-o", "pid=", "-o", "lstart="],
            capture_output=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=30,
            env={**os.environ, "LC_TIME": "C"},
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    if proc.returncode != 0:
        return {}
    starts: dict[int, float] = {}
    for line in proc.stdout.splitlines():
        parsed = _ps_start_line(line)
        if parsed is not None:
            starts[parsed[0]] = parsed[1]
    return starts


def _posix_snapshot(ports: set[int]) -> ProcessSnapshot | None:
    """`ps` for pid, parent and command line; a second `ps` for the start times; `lsof` for the
    listeners on `ports`, when present."""
    # -ww: procps cuts `args` at 80 columns when its output is no terminal, and a cut command
    # line no longer names the worktree. BusyBox's ps refuses -w (and cuts nothing): plain form.
    for wide in (["-ww"], []):
        proc = subprocess.run(
            ["ps", *wide, "-A", "-o", "pid=", "-o", "ppid=", "-o", "args="],
            capture_output=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=30,
        )
        if proc.returncode == 0:
            break
    else:
        return None
    processes: dict[int, ProcessInfo] = {}
    for line in proc.stdout.splitlines():
        parts = line.split(None, 2)
        if len(parts) < 2 or not (parts[0].isdigit() and parts[1].isdigit()):
            continue
        args = parts[2] if len(parts) == 3 else ""
        name = _image_name(args.split()[0]) if args.split() else ""
        processes[int(parts[0])] = ProcessInfo(int(parts[0]), int(parts[1]), name, args)
    if processes:
        for pid, started in _ps_start_times().items():
            if pid in processes:
                processes[pid].started = started
    listeners: dict[int, list[int]] = {}
    if ports and shutil.which("lsof"):
        for port in sorted(ports):
            out = subprocess.run(
                ["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"],
                capture_output=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=30,
            )
            pids = [int(tok) for tok in out.stdout.split() if tok.isdigit()]
            if pids:
                listeners[port] = pids
    return ProcessSnapshot(processes, listeners) if processes else None


def _process_snapshot(ports: set[int]) -> ProcessSnapshot | None:
    """Every process with its command line, and who listens on `ports`. None where the lookup is
    unavailable or fails: stopping processes is best effort and then skipped without a word."""
    try:
        return _windows_snapshot(ports) if sys.platform == "win32" else _posix_snapshot(ports)
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return None


def _kill_process(pid: int) -> bool:
    """Terminate one process (TerminateProcess on Windows, SIGTERM elsewhere)."""
    try:
        os.kill(pid, signal.SIGTERM)
        return True
    except OSError:
        return False


def _lineage(snapshot: ProcessSnapshot, pid: int) -> set[int]:
    """`pid` and its ancestors as far as the snapshot knows them."""
    chain: set[int] = {pid}
    current = snapshot.processes[pid].ppid if pid in snapshot.processes else None
    while current is not None and current not in chain:
        chain.add(current)
        current = snapshot.processes[current].ppid if current in snapshot.processes else None
    return chain


def _mentions_path(cmdline: str, path: Path) -> bool:
    """True when `cmdline` names `path` or a path under it (either slash; case-blind on
    Windows); `.../home-api` does not match `.../home-api2`."""
    target = path.as_posix().rstrip("/")
    flags = re.IGNORECASE if sys.platform == "win32" else 0
    return re.search(re.escape(target) + r"(?=$|[/\s\"':;,=])", cmdline.replace("\\", "/"), flags) is not None


def processes_to_stop(
    snapshot: ProcessSnapshot, folder: Path, port: int | None, protected: set[int],
) -> tuple[list[ProcessInfo], list[ProcessInfo]]:
    """(to stop, holders never stopped) for one worktree. Stopped: the listeners on the slice's
    port, the build and test tools whose command line names the folder, and the headless
    browsers those started. Never: a pid in `protected` (this process, its ancestors, the
    board), the NEVER_STOP images and a Claude Code process (a headless lead's names its
    worktree); one of those naming the folder is a holder."""
    stop: dict[int, ProcessInfo] = {}
    holders: list[ProcessInfo] = []
    for info in snapshot.processes.values():
        if not _mentions_path(info.cmdline, folder):
            continue
        if info.pid in protected or info.name in NEVER_STOP or is_claude_code(info):
            holders.append(info)
        elif _is_stop_tool(info.name):
            stop[info.pid] = info
    for info in snapshot.processes.values():
        if info.pid in stop or info.pid in protected or info.name not in HEADLESS_BROWSERS:
            continue
        if "--headless" not in info.cmdline.lower():
            continue
        if _mentions_path(info.cmdline, folder) or _lineage(snapshot, info.ppid) & stop.keys():
            stop[info.pid] = info
    if port is not None:
        for pid in snapshot.listeners.get(port, []):
            info = snapshot.processes.get(pid) or ProcessInfo(pid, 0, "", "")
            if pid > 4 and pid not in protected and info.name not in NEVER_STOP and not is_claude_code(info):
                stop[pid] = info
    return sorted(stop.values(), key=lambda p: p.pid), sorted(holders, key=lambda p: p.pid)


LONG_PREFIX = "\\\\?\\"  # Windows extended-length form: no 260-character limit, no normalisation
LONG_UNC_PREFIX = LONG_PREFIX + "UNC\\"


def _long_path(path: str) -> str:
    """On Windows, the extended-length form of `path` made absolute: a drive path gets `\\\\?\\` in
    front, `\\\\server\\share\\x` gives `\\\\?\\UNC\\server\\share\\x`, a path already in that form
    is kept. Elsewhere `path` unchanged."""
    if os.name != "nt" or path.startswith(LONG_PREFIX):
        return path
    full = os.path.abspath(path)
    if full.startswith("\\\\"):
        return LONG_UNC_PREFIX + full[2:]
    return LONG_PREFIX + full


def _plain_path(path: str) -> str:
    """`path` without the Windows extended-length prefix; elsewhere unchanged."""
    if os.name != "nt" or not path.startswith(LONG_PREFIX):
        return path
    if path.startswith(LONG_UNC_PREFIX):
        return "\\\\" + path[len(LONG_UNC_PREFIX):]
    return path[len(LONG_PREFIX):]


def _nested_git_dir(folder: Path) -> Path | None:
    """The first `.git` directory anywhere under `folder` (a worktree holds a `.git` file). The
    walk goes through `_long_path`: a plain walk on Windows stops without a word at 260 characters."""
    for current, dirnames, _ in os.walk(_long_path(str(folder))):
        if ".git" in dirnames:
            return Path(_plain_path(current)) / ".git"
    return None


def _norm_path(path: Path) -> Path:
    return Path(os.path.normcase(str(path.resolve())))


def _is_junction(path: Path) -> bool:
    """A Windows junction; `os.path.isjunction` exists from Python 3.12 only, and before it a
    junction is never reported (`is_symlink` still catches a symbolic link)."""
    check = getattr(os.path, "isjunction", None)
    return bool(check(path)) if check is not None else False


def protected_refusal(folder: Path, protected: list[tuple[str, Path]]) -> str | None:
    """`it is or contains the <label> <path>` when `folder` is a protected checkout (home, the
    main checkout) or an ancestor of one; None otherwise."""
    target = _norm_path(folder)
    for label, guarded in protected:
        checkout = _norm_path(guarded)
        if checkout == target or target in checkout.parents:
            return f"it is or contains the {label} {guarded.as_posix()}"
    return None


def leftover_refusal(folder: Path, stored: list[Path], protected: list[tuple[str, Path]]) -> str | None:
    """Why a folder git no longer lists may not be deleted, or None. Required, all of them: it
    is on the stored worktree list; it is no protected checkout (home, the main checkout) and
    no ancestor of one; it is no link; it holds no `.git` directory."""
    target = _norm_path(folder)
    if not any(_norm_path(entry) == target for entry in stored):
        return "not on the stored worktree list"
    guarded = protected_refusal(folder, protected)
    if guarded is not None:
        return guarded
    if folder.is_symlink() or _is_junction(folder):
        return "it is a link"
    nested = _nested_git_dir(folder)
    if nested is not None:
        return f"it holds a .git directory: {nested.as_posix()}"
    return None


RMTREE_HAS_ONEXC = sys.version_info >= (3, 12)  # shutil.rmtree(onexc=) is 3.12+; older Pythons get onerror


def _rmtree_once(folder: Path) -> str | None:
    """One pass at deleting `folder`, clearing read-only bits on the way. None when it is gone,
    else the first path that could not be deleted, in its plain form. The delete goes through
    `_long_path`, so a path past 260 characters on Windows is deleted, not reported as locked."""
    failed: list[str] = []
    target_path = _long_path(str(folder))

    def retry(func: Callable[..., Any], path: str, exc: BaseException) -> None:
        try:
            for target in (path, os.path.dirname(path)):
                if os.path.lexists(target):
                    os.chmod(target, os.lstat(target).st_mode | stat.S_IWRITE)
            func(path)
        except OSError:
            if not failed:
                failed.append(Path(_plain_path(path)).as_posix())
    if RMTREE_HAS_ONEXC:
        shutil.rmtree(target_path, onexc=retry)
    else:  # `onexc` is 3.12+; `onerror` passes (func, path, exc_info) instead of the exception
        shutil.rmtree(target_path, onerror=lambda func, path, info: retry(func, path, info[1]))
    if not Path(target_path).exists():
        return None
    return failed[0] if failed else Path(_plain_path(str(folder))).as_posix()


def delete_leftover(folder: Path, sleep: Callable[[float], None] = time.sleep) -> str | None:
    """Up to LEFTOVER_TRIES passes, LEFTOVER_PAUSE apart. None when the folder is gone, else the
    first path the last pass could not delete."""
    failed: str | None = None
    for attempt in range(LEFTOVER_TRIES):
        if attempt:
            sleep(LEFTOVER_PAUSE)
        failed = _rmtree_once(folder)
        if failed is None:
            return None
    return failed


def remove_empty_repo_folder(worktree: Path, repo_name: str) -> bool:
    """Delete `<worktree_root>/<repo>` once `worktree`, a folder directly in it, is gone and nothing
    else is left there. Only that exact folder: a flat worktree sits in the worktree root, which is
    never touched, and a folder that holds anything (a worktree, a file) is kept."""
    folder = worktree.parent
    if os.path.normcase(folder.name) != os.path.normcase(repo_name):
        return False
    if _norm_path(folder.parent) != _norm_path(worktrees_dir()) or not folder.is_dir():
        return False
    try:
        folder.rmdir()
    except OSError:
        return False
    return True


def _integration_folder_wave(state: State, home: Path, folder: Path) -> int | None:
    """The wave an integration folder's name belongs to, in the old layout
    (`<repo>-integrate-<slug>[-wN]`) or the new one (`integrate-<slug>[-wN]`); None for a name no
    wave up to the header's produces."""
    repo = _main_repo_name(home)
    for wave in range(max(int(state.header["wave"] or "1"), 1), 0, -1):
        suffix = f"-w{wave}" if wave >= 2 else ""
        names = (f"{repo}-integrate-{state.slug}{suffix}", f"integrate-{state.slug}{suffix}")
        if os.path.normcase(folder.name) in {os.path.normcase(name) for name in names}:
            return wave
    return None


def _integration_folder_merged(state: State, home: Path, folder: Path, trunk_ref: str) -> bool:
    """An unregistered integration folder, judged from home: its own HEAD cannot be read once
    git has unregistered it, so the integration branch its name belongs to (wave suffix) must
    be an ancestor of `trunk_ref`. A name no wave produces is not merged."""
    wave = _integration_folder_wave(state, home, folder)
    if wave is None:
        return False
    branch = integration_branch_name(state.slug, wave)
    ref = next(
        (r for r in (f"refs/heads/{branch}", f"refs/remotes/origin/{branch}") if gs._ref_exists(r, home)), None
    )
    return ref is not None and gs._is_ancestor(ref, trunk_ref, home)


def remove_worktrees(
    state: State, root: Path, trunk: str, sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Remove the worktrees this roadmap made, once their work is in `origin/<trunk>`.

    Candidates are only the slice rows' `worktree` cells and the header
    `integration-worktree`, never `git worktree list`. Skip reasons, in this order:
    repo missing (an other-repo slice whose home and path are both gone), absent, outside the
    worktree folder, cut in progress (a row that carries a cut text), protected, not merged,
    dirty, leftover kept, git refused, locked. A slice is merged by `branch_merged` (a slice
    whose head is still its base-sha is not); the integration worktree when its checked-out
    head is an ancestor of the trunk ref. An other-repo slice's worktree is judged against
    that repository's `origin/<trunk>` and removed from its home.

    Before `git worktree remove`, the processes holding the worktree are stopped
    (`processes_to_stop`). A folder git no longer lists (it unregistered the worktree but a
    locked file kept the folder, in this pass or an earlier one) is deleted by
    `delete_leftover` under `leftover_refusal`'s guards; still there, it is skipped as
    `locked: <first path>`. `stopped` is in the payload only when something was stopped."""
    fetch_origin(root)
    trunk_ref = f"origin/{trunk}"
    # repo name -> (where its git commands run, its trunk ref), fetched once when first needed;
    # None when neither its home nor its path exists
    other_roots: dict[str, tuple[Path, str] | None] = {}

    def where(row: dict[str, str] | None) -> tuple[Path, str] | None:
        name = slice_repo(row) if row is not None else ""
        repo = next((r for r in state.repos if r["name"] == name), None) if name else None
        if repo is None:
            return root, trunk_ref
        if name not in other_roots:
            repo_root = next((Path(c) for c in (repo["home"], repo["path"]) if c and Path(c).is_dir()), None)
            if repo_root is not None:
                fetch_origin(repo_root)
            other_roots[name] = None if repo_root is None else (repo_root, f"origin/{repo['trunk']}")
        return other_roots[name]
    candidates: list[tuple[str, dict[str, str] | None]] = [
        (row["worktree"], row) for row in state.slices if row["worktree"]
    ]
    if state.header["integration-worktree"]:
        candidates.append((state.header["integration-worktree"], None))
    stored = [Path(path) for path, _ in candidates]
    folder_root_shown = worktrees_dir().as_posix()
    folder_root = _norm_path(worktrees_dir())
    removed: list[str] = []
    skipped: list[dict[str, str]] = []
    stopped: list[dict[str, Any]] = []
    # run root -> the paths `git worktree list` names there; None when git could not say
    listed: dict[str, list[Path] | None] = {}

    def registered(folder: Path, run_root: Path, fresh: bool = False) -> bool | None:
        key = str(run_root)
        if fresh or key not in listed:
            out = gs._git_out(["worktree", "list", "--porcelain"], run_root)
            listed[key] = None if out is None else [Path(e["path"]) for e in gs.parse_worktrees(out)]
        entries = listed[key]
        return None if entries is None else any(gs._same_path(entry, folder) for entry in entries)

    ports = {int(row["port"]) for row in state.slices if row["worktree"] and row["port"].isdigit()}
    snapshots: list[ProcessSnapshot | None] = []  # taken once, when the first candidate needs it

    def snapshot() -> ProcessSnapshot | None:
        if not snapshots:
            snapshots.append(_process_snapshot(ports))
        return snapshots[0]

    def stop_processes(folder: Path, port: int | None) -> list[ProcessInfo]:
        """Stop what holds `folder`; return the never-stopped holders."""
        snap = snapshot()
        if snap is None:
            return []
        protected = _lineage(snap, os.getpid()) | {os.getpid(), os.getppid()}
        board = _board_pid(state)
        if board is not None:
            protected.add(board)
        targets, holders = processes_to_stop(snap, folder, port, protected)
        for info in targets:
            if _kill_process(info.pid):
                label = info.name or "process"
                stopped.append({"path": folder.as_posix(), "pid": info.pid, "name": label})
                append_log(state, f"stopped {label} pid {info.pid} in {folder.as_posix()}")
                snap.processes.pop(info.pid, None)
        if targets:
            sleep(STOP_SETTLE)
        return holders

    guards: dict[str, list[tuple[str, Path]]] = {}

    def protected_roots(run_root: Path) -> list[tuple[str, Path]]:
        """Home and the main checkout, of this repository and of the one `run_root` is in."""
        key = str(run_root)
        if key not in guards:
            found = [("home", root), ("main checkout", main_checkout(root))]
            if Path(state.header["home"]).is_dir():
                found.append(("home", Path(state.header["home"])))
            if not gs._same_path(run_root, root):
                found += [("home", run_root), ("main checkout", main_checkout(run_root))]
            guards[key] = found
        return guards[key]

    def record_removal(path: str, row: dict[str, str] | None, run_root: Path) -> None:
        removed.append(path)
        remove_empty_repo_folder(Path(path), _main_repo_name(run_root))
        line = f"removed worktree {path}"
        # once per path: a leftover deleted after an earlier pass must not log it a second time
        if not any((m := REMOVED_LOG_RE.match(entry.strip())) and m.group(1) == path
                   for entry in state.sections.get("Log", "").splitlines()):
            append_log(state, line)
        if row is None:
            state.header["integration-worktree"] = ""

    for path, row in candidates:
        worktree = Path(path)
        located = where(row)
        if located is None:
            skipped.append({"path": path, "reason": "repo missing"})
            continue
        run_root, row_trunk_ref = located
        if not worktree.is_dir():
            skipped.append({"path": path, "reason": "absent"})
            continue
        # a `worktree` cell is a committed value a pull request or an agent can change: only a folder under the
        # worktree root (symlinks and `..` resolved) is ever touched. The root itself, not `<root>/<repo>/`:
        # roadmaps of an older version keep their folders directly under it.
        if folder_root not in _norm_path(worktree).parents:
            skipped.append({"path": path, "reason": f"outside the worktree folder {folder_root_shown}"})
            continue
        # before `cut --done` the head is past `base-sha` by the cut merges alone, so a slice parked in
        # the middle of a cut whose dependencies then land would read as merged under its agent
        if row is not None and cut_text_held(row["blocked"]):
            skipped.append({"path": path, "reason": "cut in progress"})
            continue
        # every candidate, registered or not, before any process is stopped or anything removed:
        # a `worktree` cell may name home or the main checkout (`set slice` takes any path), and
        # `git worktree remove` would then empty it
        protected = protected_roots(run_root)
        guarded = protected_refusal(worktree, protected)
        if guarded is not None:
            skipped.append({"path": path, "reason": f"protected: {guarded}"})
            continue
        # None (git could not list) counts as registered: only a folder git positively no longer
        # lists is ever deleted by hand
        leftover = registered(worktree, run_root) is False
        if row is not None:
            merged = branch_merged(row["branch"] or f"feature/{row['id']}", row["base-sha"], row_trunk_ref, run_root)
        elif leftover:
            merged = _integration_folder_merged(state, root, worktree, trunk_ref)
        else:
            merged = gs._is_ancestor("HEAD", trunk_ref, worktree)
        if not merged:
            skipped.append({"path": path, "reason": "not merged"})
            continue
        # The dirty check is skipped for an unregistered folder on purpose: it has no work tree
        # git can read any more, and the `git worktree remove` that unregistered it verified the
        # tree was clean before it deleted anything.
        if not leftover and worktree_dirty_paths(worktree):
            skipped.append({"path": path, "reason": "dirty"})
            continue
        # every guard runs before any process is stopped: a folder git no longer lists meets the leftover
        # guards here, not after its processes are gone
        if leftover:
            refusal = leftover_refusal(worktree, stored, protected)
            if refusal is not None:
                skipped.append({"path": path, "reason": f"leftover kept: {refusal}"})
                continue
        port = int(row["port"]) if row is not None and row["port"].isdigit() else None
        holders = stop_processes(worktree, port)
        if not leftover:
            error = _remove_worktree(path, run_root)
            if error is None and not worktree.exists():
                record_removal(path, row, run_root)
                continue
            if error is not None and registered(worktree, run_root, fresh=True) is not False:
                skipped.append({"path": path, "reason": f"git refused: {error}"})
                continue
            # git unregistered the worktree but left the folder (a locked file on Windows): the leftover
            # guards, which a registered folder never met above
            refusal = leftover_refusal(worktree, stored, protected)
            if refusal is not None:
                skipped.append({"path": path, "reason": f"leftover kept: {refusal}"})
                continue
        failed = delete_leftover(worktree, sleep)
        if failed is None:
            record_removal(path, row, run_root)
            continue
        reason = f"locked: {failed}"
        if holders:
            reason += f" (held by {holders[0].name or 'process'} pid {holders[0].pid})"
        skipped.append({"path": path, "reason": reason})
    if removed or stopped:
        save_state(state)
    payload: dict[str, Any] = {"removed": removed, "skipped": skipped}
    if stopped:
        payload["stopped"] = stopped
    return payload


def existing_target(root: Path, worktree: str, branch: str, base_sha: str) -> str:
    """What an idempotent (re)dispatch finds on disk: none | branch | worktree | mismatch.

    Run records `base-sha` before it creates anything, so a branch this roadmap made always
    descends from the row's `base-sha`. An existing branch without one, or not descending from
    it, is an earlier life of the same id (roadgit never deletes a feature branch after a merge):
    mismatch, never adopted. A registered worktree whose directory is gone (prunable) is a mismatch too."""
    branch_exists = gs._ref_exists(f"refs/heads/{branch}", root)
    ours = branch_exists and descends_from(f"refs/heads/{branch}", base_sha, root)
    entries = gs.parse_worktrees(gs._git_out(["worktree", "list", "--porcelain"], root) or "")
    registered = next((wt for wt in entries if gs._same_path(Path(wt["path"]), Path(worktree))), None)
    if registered is not None:
        if registered.get("prunable") or not Path(worktree).is_dir():
            return "mismatch"
        return "worktree" if registered.get("branch") == branch and ours else "mismatch"
    if Path(worktree).exists():
        return "mismatch"
    if not branch_exists:
        # pushed by a lead on another machine (a roadmap taken over): `git worktree add <worktree> <branch>`
        # makes the local branch from `origin/<branch>`, when that one descends from the row's `base-sha`
        remote = f"refs/remotes/origin/{branch}"
        if gs._ref_exists(remote, root) and descends_from(remote, base_sha, root):
            return "branch"
        return "none"
    return "branch" if ours else "mismatch"


def open_dependency_branches(state: State, row: dict[str, str], by_id: dict[str, dict[str, Any]]) -> list[str]:
    """The branches a slice is cut from under the `integrate` policy, in `depends-on` order: the
    first is its base, the others are merged into it. A dependency already merged into the trunk
    is in the trunk; only open ones of this repository count (other-repo slices are per-slice,
    their branches share no history). Empty for any other policy and for an other-repo slice."""
    if state.header["merge-policy"] != "integrate" or slice_repo(row):
        return []
    # each one reaches git (the cut's base and merges): a cell that is no branch name is refused, naming its slice
    return [
        slice_git_cell({"id": d, "branch": by_id.get(d, {}).get("branch") or ""}, "branch")
        for d in split_list(row["depends-on"])
        if by_id.get(d, {}).get("status") != "merged" and not slice_repo(by_id.get(d, {"lane": "repo"}))
    ]


def cut_remaining(root: Path, target_ref: str, dep_branches: list[str], from_scratch: bool) -> list[str]:
    """The dependency branches still to merge at the cut. `from_scratch` (the slice's branch does
    not exist yet): every one but the first, which is the base the branch is cut from. Else the
    ones that are not yet ancestors of `target_ref` (a ref or `HEAD`, judged in `root`), whatever
    interrupted the cut."""
    if from_scratch:
        return dep_branches[1:]
    return [dep for dep in dep_branches if not gs._is_ancestor(f"refs/heads/{dep}", target_ref, root)]


def derive_concurrency(state: State) -> int:
    """`auto`: the header wave's slices, in any repository, that depend on nothing in that same
    wave (the ones that can build side by side from the start), clamped to 1..4."""
    wave = int(state.header["wave"] or "1")
    current = {row["id"] for row in state.slices if is_work(row) and int(row["wave"] or "1") == wave}
    free = sum(
        1 for row in state.slices
        if row["id"] in current and not any(dep in current for dep in split_list(row["depends-on"]))
    )
    return max(1, min(4, free))


def effective_concurrency(state: State) -> int:
    """How many slices may build at once: the header integer, or `derive_concurrency` for `auto`."""
    value = state.header.get("concurrency", "auto")
    return int(value) if value.isdigit() else derive_concurrency(state)


def open_planners(state: State, statuses: dict[str, str]) -> list[dict[str, Any]]:
    """The planners that run now (open `agent` records of role `planner`, their slice still `triaged`):
    each holds one of the `concurrency` slots, with the leads, until it ends."""
    header_wave = int(state.header["wave"] or "1")
    return [
        {"id": record["subject"], "name": record["name"], "since": record["since"]}
        for record in agent_records(state).values()
        if record["role"] == "planner" and record["open"] and not _record_moved_on(state, record, statuses, header_wave)
    ]


def _waits_out_a_limit(state: State, statuses: dict[str, str]) -> bool:
    """An agent record that ended `limit` and waits for its restart: no new planner starts meanwhile."""
    header_wave = int(state.header["wave"] or "1")
    return any(
        not record["open"] and record["outcome"] == "limit"
        and not _record_moved_on(state, record, statuses, header_wave)
        for record in agent_records(state).values()
    )


def next_plan_now(
    state: State, root: Path, by_id: dict[str, dict[str, Any]], slots_left: int,
) -> list[dict[str, Any]]:
    """The slices of a later wave to plan now: `triaged`, not sit-in, not blocked, with no open planner and
    no plan on disk, whose every `plan-after` slice is built (`slice_built`) in the same repository. At most
    `slots_left` of them, in dependency order; none unless the run is `running`, no slice is paused, no agent
    waits out a usage limit, and a slot is left after every lead `dispatch` lists (`slots_left`). Local reads only."""
    statuses = {sid: item.get("status", "") for sid, item in by_id.items()}
    if state.header["status"] != "running" or "paused" in statuses.values() or _waits_out_a_limit(state, statuses):
        return []
    header_wave = int(state.header["wave"] or "1")
    rows = {row["id"]: row for row in state.slices}
    records = agent_records(state)
    found: list[dict[str, Any]] = []
    for sid in _dependency_order(state):
        row = rows.get(sid)
        if row is None or not is_work(row) or len(found) >= slots_left:
            continue
        if int(row["wave"] or "1") <= header_wave or statuses.get(sid) != "triaged":
            continue
        if parse_context_block(state.context.get(sid, ""))["sit_in"]:
            continue
        record = records.get(agent_name("planner", sid))
        if (record is not None and record["open"]) or plan_check(state, root, sid)["ok"]:
            continue
        after = [rows.get(dep) for dep in split_list(row["plan-after"])]
        if not after or any(
            dep is None or slice_repo(dep) != slice_repo(row) or not slice_built(state, root, dep) for dep in after
        ):
            continue
        reads = []
        for dep in after:
            assert dep is not None
            branch = dep["branch"] or f"feature/{dep['id']}"
            reads.append({
                "slice": dep["id"], "worktree": dep["worktree"],
                "head": gs._git_out(["rev-parse", f"refs/heads/{branch}"], root) or "",
            })
        found.append({"id": sid, "reads": reads})
    return found


def next_dispatch(state: State, payload: dict[str, Any], root: Path) -> dict[str, Any]:
    """The slices to launch now and why the rest wait. An other-repo slice is cut in its
    Repos row's home from that repository's `origin/<trunk>` (from the payload, no new fetch),
    its worktree named after that repository, its port from that row's `setup-port-base`."""
    by_id = {s["id"]: s for s in payload["slices"]}
    trunk_ref = payload.get("trunk_ref") or "HEAD"
    building = [s["id"] for s in payload["slices"] if s["status"] == "building"]
    planning = open_planners(state, {sid: item.get("status", "") for sid, item in by_id.items()})
    slots = max(0, effective_concurrency(state) - len(building) - len(planning))
    home = Path(state.header["home"])
    repos = {r["name"]: r for r in payload.get("repos", [])}
    dispatch: list[dict[str, Any]] = []
    waiting: dict[str, str] = {}
    for sid in _dependency_order(state):
        item = by_id.get(sid)
        if item is None or not is_work(item) or item["status"] in ("merged", "building", "pr-open", "parked"):
            continue
        name = slice_repo(item)
        repo = repos.get(name) if name else None
        if name and repo is None:
            waiting[sid] = f"repo {name} not in Repos"
            continue
        if repo is not None and not repo["home_ok"]:
            waiting[sid] = f"repo {name} home missing: {repo['home']}"
            continue
        if repo is not None and not repo["trunk_ref"]:
            waiting[sid] = f"repo {name} trunk {repo['trunk']} not found in {repo['home']}"
            continue
        if item["status"] == "paused":  # its lead is dead and waits for `relaunch`; it holds no slot
            waiting[sid] = item.get("blocked", "")
            continue
        if item["status"] == "blocked":
            waiting[sid] = f"blocked: {item.get('blocked', '')}"
            continue
        if item["status"] == "queued":
            missing = [d for d in split_list(item.get("depends-on", "")) if by_id.get(d, {}).get("status") != "merged"]
            waiting[sid] = "depends on " + ", ".join(missing) if missing else "later wave"
            continue
        if item["status"] != "planned":
            waiting[sid] = item["status"]
            continue
        if recheck_due(state, sid):  # planned early: nobody builds on code the integration changed unchecked
            waiting[sid] = RECHECK_DUE
            continue
        if early_plan_standing(state, sid)[1] == "blocked":  # whatever the row says: a crash before `set blocked=`
            waiting[sid] = RECHECK_BLOCKED
            continue
        gate = _open_gate_for(sid, state)
        if gate:
            waiting[sid] = f"gate {gate} open"
            continue
        if len(dispatch) >= slots:
            waiting[sid] = "no free slot"
            continue
        index = next(i for i, row in enumerate(state.slices) if row["id"] == sid)
        row = state.slices[index]
        if repo is not None:
            run_root, base_ref = Path(repo["home"]), repo["trunk_ref"]
            base = repo_row(state, name)["setup-port-base"]
        else:
            run_root, base_ref = root, trunk_ref
            base = state.header["setup-port-base"]
        # the payload's branch, base-sha and dependency branches go to the orchestrator's git commands
        branch = slice_git_cell(row, "branch")
        worktree = slice_worktree(row, run_root if repo is not None else home, branch)
        merge_in: list[str] = []
        base_spec = base_ref
        existing = existing_target(run_root, worktree, branch, slice_git_cell(row, "base-sha"))
        dep_branches = open_dependency_branches(state, row, by_id) if repo is None else []
        if dep_branches:
            base_ref = dep_branches[0]
            base_spec = f"refs/heads/{base_ref}"
            target = f"refs/heads/{branch}"
            if existing == "branch" and not gs._ref_exists(target, run_root):  # on origin only (`existing_target`)
                target = f"refs/remotes/origin/{branch}"
            merge_in = cut_remaining(
                run_root, target, dep_branches, from_scratch=existing not in ("branch", "worktree"),
            )
        base_sha = gs._git_out(["rev-parse", base_spec], run_root) or ""
        dispatch.append({
            "id": sid, "repo": name, "home": (run_root if repo is not None else home).as_posix(),
            "worktree": worktree, "branch": branch,
            "port": row["port"] or (str(int(base) + index) if base.isdigit() else ""),
            "base_sha": row["base-sha"] or base_sha, "base_ref": base_ref, "merge_in": merge_in,
            "existing": existing,
        })
    plan_now = next_plan_now(state, root, by_id, slots - len(dispatch))
    return {
        "dispatch": dispatch, "building": building, "waiting": waiting, "slots": slots,
        "planning": planning, "plan_now": plan_now,
    }


# --------------------------------------------------------------------------
# cut: the merges at a slice's branch cut, checked by `cut-check`, recorded by `cut`
# --------------------------------------------------------------------------

CUT_MARKER_LINE_RE = re.compile(rb"^(?:<{7}|>{7})[^\n]*", re.MULTILINE)
CUT_LOG_RE = re.compile(r"^- \d{4}-\d{2}-\d{2} \d{2}:\d{2} cut (\S+): (.*)$")
CUT_START_RE = re.compile(r"resolving (\S+) \(start (\d+)[,)]")
CUT_UNCOUNTED_RE = re.compile(r"resolving \S+ \(after limit\)")


def _git_paths(args: list[str], cwd: Path) -> list[str]:
    """The paths a `-z` git command prints, exactly; [] when git fails."""
    proc = gs._git(args, cwd)
    return [path for path in proc.stdout.split("\0") if path] if proc.returncode == 0 else []


def _marker_lines(data: bytes) -> set[bytes]:
    """The lines of `data` that start with seven `<` or seven `>`, without their line end."""
    return {line.rstrip(b"\r") for line in CUT_MARKER_LINE_RE.findall(data)}


def _parent_marker_lines(worktree: Path, parent: str, name: str) -> set[bytes]:
    """The marker lines of `name` as the commit `parent` holds it; none when it has no such file."""
    try:
        proc = subprocess.run(
            ["git", "show", f"{parent}:{name}"], cwd=str(worktree), capture_output=True, timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        return set()
    return _marker_lines(proc.stdout) if proc.returncode == 0 else set()


def cut_markers(worktree: Path, base_sha: str) -> list[str]:
    """Paths that a merge commit of the cut (a merge on the first-parent line from `base_sha` to
    the head) changed against every one of its parents and that hold a line starting with seven `<`
    or seven `>` which none of its parents' versions of that file holds: a resolution that kept a
    conflict marker. A file the merge did not touch is never read, whatever it holds; a marker line
    that a parent already quoted (a document about conflicts) is not a leftover."""
    if not base_sha:
        return []
    proc = gs._git(["rev-list", "--merges", "--first-parent", "--parents", f"{base_sha}..HEAD"], worktree)
    if proc.returncode != 0:
        return []
    found: set[str] = set()
    for line in proc.stdout.splitlines():
        commit, *parents = line.split()
        changed: set[str] | None = None
        for parent in parents:
            names = set(_git_paths(["diff", "--name-only", "-z", parent, commit], worktree))
            changed = names if changed is None else changed & names
        for name in sorted(changed or ()):
            try:
                data = (worktree / name).read_bytes()
            except OSError:
                continue
            lines = _marker_lines(data)
            if lines:
                held: set[bytes] = set()
                for parent in parents:
                    held |= _parent_marker_lines(worktree, parent, name)
                if lines - held:
                    found.add(name)
    return sorted(found)


def cut_check(
    state: State, root: Path, slice_id: str, by_id: dict[str, dict[str, Any]] | None = None, use_gh: bool = True,
) -> dict[str, Any]:
    """`cut-check <id>`, read-only, judged in the slice's worktree: `in_progress` (a MERGE_HEAD),
    `merging` (the dependency branch whose head is that MERGE_HEAD, `stale` when it is the head of
    none, null when no merge is in progress), `unmerged` (the conflicted paths), `remaining` (the
    dependency branches not yet in the branch, as `dispatch`'s `merge_in`), `markers`
    (`cut_markers`), `dirty` (changed and untracked paths that are not ignored, when no merge is in
    progress), `tip` (the head), `ok` (nothing in progress, nothing remaining, no marker,
    nothing dirty) and `answer` (the owner's stored answer, `cut_answer_of`, or None). `by_id` is the
    status payload's slices by id (read when not given)."""
    row = slice_row(state, slice_id)
    if not row["worktree"] or not Path(row["worktree"]).is_dir():
        raise RoadmapError(f"slice {slice_id} has no worktree on disk: nothing to check")
    worktree = Path(row["worktree"])
    if by_id is None:
        by_id = {item["id"]: item for item in gather_status(root, state.slug, None, use_gh=use_gh)["slices"]}
    merge_head = gs._git_out(["rev-parse", "-q", "--verify", "MERGE_HEAD"], worktree)
    merging: str | None = None
    if merge_head:
        every = [by_id.get(d, {}).get("branch") or f"feature/{d}" for d in split_list(row["depends-on"])]
        merging = next(
            (b for b in every if gs._git_out(["rev-parse", "-q", "--verify", f"refs/heads/{b}^{{commit}}"], worktree) == merge_head),
            "stale",
        )
    unmerged = _git_paths(["diff", "--name-only", "--diff-filter=U", "-z"], worktree)
    remaining = cut_remaining(worktree, "HEAD", open_dependency_branches(state, row, by_id), from_scratch=False)
    markers = cut_markers(worktree, slice_git_cell(row, "base-sha"))  # a bare `rev-list` argument there
    dirty = [] if merge_head else worktree_dirty_paths(worktree)
    return {
        "id": slice_id, "branch": slice_git_cell(row, "branch"), "worktree": worktree.as_posix(),
        "in_progress": bool(merge_head), "merging": merging, "unmerged": unmerged, "remaining": remaining,
        "markers": markers, "dirty": dirty, "tip": gs._git_out(["rev-parse", "HEAD"], worktree) or "",
        "ok": not (merge_head or unmerged or remaining or markers or dirty),
        "answer": cut_answer_of(state, slice_id),  # the owner's stored answer, as in `status`'s `cut`
    }


def cut_starts(state: State, slice_id: str, branch: str) -> int:
    """The agent starts counted for `branch` of this slice since the owner's last answer, read
    from the Log so that a compaction or a fresh session cannot lose them: the number of the most
    recent counted start line, 0 when a line that ends the count (a question, a clear, a done) or
    a start for another branch comes first. An `after limit` start is skipped."""
    for line in reversed(state.sections.get("Log", "").splitlines()):
        match = CUT_LOG_RE.match(line.strip())
        if match is None or match.group(1) != slice_id or CUT_UNCOUNTED_RE.match(match.group(2)):
            continue
        started = CUT_START_RE.match(match.group(2))
        if started is not None and started.group(1) == branch:
            return int(started.group(2))
        return 0
    return 0


def _cut_row(state: State, slice_id: str) -> dict[str, str]:
    """The slice's row, refused when it carries a block that is not a cut text: `cut` never
    changes a person's block or a pause."""
    row = slice_row(state, slice_id)
    if row["blocked"] and not cut_text_held(row["blocked"]):
        raise RoadmapError(
            f"slice {slice_id} is blocked: {row['blocked']}. cut writes and clears only its own texts;"
            f" once the cause is gone, clear it with: set slice {slice_id} blocked="
        )
    return row


def _cut_save(state: State, line: str, now: datetime | None) -> None:
    append_log(state, line, now)
    save_state(state)


def cut_resolving(
    state: State, slice_id: str, branch: str, after_limit: bool = False, now: datetime | None = None,
) -> dict[str, Any]:
    """`cut <id> --resolving <branch>`: `blocked` becomes `cut: resolving <branch>`, and one Log
    line (`cut <id>: resolving <branch> (start <n>)`) counts this start of an agent for that
    branch. A row that held a question was answered by the owner: its first start is 1 and the
    line says so. `after_limit` logs a start that does not count (the agent died on a usage
    limit); `start` is then the number of the last counted one. The same holds without it when the
    cut agent's record (`cut-<id>`) last ended `limit`, so a fresh session does not count that start."""
    row = _cut_row(state, slice_id)
    record = agent_records(state).get(agent_name("cut", slice_id))
    after_limit = after_limit or (record is not None and not record["open"] and record["outcome"] == "limit")
    text = cut_resolving_text(branch)
    held = cut_of(row["blocked"])
    answered = held is not None and held["state"] == "question"
    previous = 0 if answered else cut_starts(state, slice_id, branch)
    if after_limit:
        start, detail = previous, "after limit"
    else:
        start = previous + 1
        detail = f"start {start}" + (", owner answered" if answered else "")
    row["blocked"] = text
    line = f"cut {slice_id}: resolving {branch} ({detail})"
    _cut_save(state, line, now)
    return {"id": slice_id, "branch": branch, "blocked": text, "start": start, "counted": not after_limit, "log": line}


def cut_question(state: State, slice_id: str, report_text: str, now: datetime | None = None) -> dict[str, Any]:
    """`cut <id> --question-from <report file>`: the parsed cut report (`status: blocked`, its
    question and recommendation) becomes `cut conflict: <branch>: <question> Recommended:
    <recommended>; owner: user`. The script writes the text itself from the file, so what an
    agent wrote never passes through a shell line. Refused: a report of another slice, a `done`
    report, a branch other than the one the row says is being resolved."""
    row = _cut_row(state, slice_id)
    report = parse_report(report_text, "cut")
    if report["slice"] != slice_id:
        raise RoadmapError(f"the cut report is for slice {report['slice']!r}, not {slice_id!r}")
    if report["status"] != "blocked":
        raise RoadmapError("the cut report says done: it holds no question")
    branch = report["branch"].strip("`")
    held = cut_of(row["blocked"])
    if held is not None and held["state"] == "resolving" and held["branch"] != branch:
        raise RoadmapError(f"the cut report names {branch}, but slice {slice_id} is resolving {held['branch']}")
    text = cut_question_text(branch, report["question"], report["recommended"])
    row["blocked"] = text
    line = f"cut {slice_id}: question on {branch}: {report['question'].strip()}"
    _cut_save(state, line, now)
    return {
        "id": slice_id, "branch": branch, "blocked": text, "question": report["question"].strip(),
        "recommended": report["recommended"].strip(), "log": line,
    }


# the cut lines after which a stored answer no longer holds: a new question (`--question-from`, `--no-report`)
# and each line `--done` writes (a moved base-sha, a kept one, a cleared text). `--clear`'s own line is
# `cleared` alone or with `(resolved: ...)`, so it is none of these.
CUT_ANSWER_ENDED_RE = re.compile(r"(?:question on |no report on |done, base-sha |base-sha \S+ kept, |cleared, cleared the cut text$)")


def cut_answer_of(state: State, slice_id: str) -> str | None:
    """The owner's answer to the slice's cut question, stored by `cut <id> --answer-from`: the text of the
    last `cut <id> answer:` line that no later new question and no `--done` of that slice follows, else
    None (a state the released version wrote has none). A start (`--resolving`), a `--clear` and a
    `--stop` leave it standing: a fresh session still writes it into the problem file."""
    answer: str | None = None
    for line in _log_lines(state):
        match = CUT_ANSWER_LOG_RE.match(line)
        if match is not None:
            if match.group(2) == slice_id:
                answer = match.group(3)
            continue
        match = CUT_LOG_RE.match(line)
        if match is not None and match.group(1) == slice_id and CUT_ANSWER_ENDED_RE.match(match.group(2)):
            answer = None
    return answer


def cut_with_answer(state: State, slice_id: str, cut: dict[str, str] | None) -> dict[str, Any] | None:
    """`cut_of`'s dict with the stored `answer` beside it (the `cut` key of `status`), None for no cut."""
    return None if cut is None else {**cut, "answer": cut_answer_of(state, slice_id)}


def cut_answer(state: State, slice_id: str, text: str, now: datetime | None = None) -> dict[str, Any]:
    """`cut <id> --answer-from <file>`: the owner's answer, stored before it is applied, as one Log line
    `cut <id> answer: <text>`, so a fresh session applies it and does not ask again. The text passes the
    free-value check (one line, no `status=`, not empty) and is never cut short: one over AGENT_REPORT_MAX
    characters is refused. Refused for a row whose `blocked` is not a `cut conflict:` question. The row is
    not changed; the caller saves."""
    row = _cut_row(state, slice_id)
    held = cut_of(row["blocked"])
    if held is None or held["state"] != "question":
        raise RoadmapError(f"slice {slice_id} holds no cut question: there is nothing to answer, nothing changed")
    value = " ".join(check_free_value(text, "cut --answer-from").split())
    if len(value) > AGENT_REPORT_MAX:
        raise RoadmapError(
            f"cut --answer-from: the answer is {len(value)} characters, over the limit of {AGENT_REPORT_MAX} characters"
            " (a stored answer is never cut short); nothing changed"
        )
    answer = neutralise_report_text(value)
    line = f"cut {slice_id} answer: {answer}"
    append_log(state, line, now)
    return {"id": slice_id, "answer": answer, "log": line}


def cut_no_report(state: State, slice_id: str, branch: str, now: datetime | None = None) -> dict[str, Any]:
    """`cut <id> --no-report <branch>`: the agent gave no usable answer; the row gets the same
    form as any question, with a question and a recommendation of its own (try once more), so
    every `cut conflict:` row can be answered with `yes`."""
    row = _cut_row(state, slice_id)
    question = CUT_NO_REPORT_QUESTION.format(branch=branch)
    text = cut_question_text(branch, question, CUT_NO_REPORT_RECOMMENDED)
    row["blocked"] = text
    line = f"cut {slice_id}: no report on {branch}"
    _cut_save(state, line, now)
    return {
        "id": slice_id, "branch": branch, "blocked": text, "question": question,
        "recommended": CUT_NO_REPORT_RECOMMENDED, "log": line,
    }


def cut_clear(
    state: State, slice_id: str, report_text: str | None = None, now: datetime | None = None,
) -> dict[str, Any]:
    """`cut <id> --clear [--report-from <file>]`: empties a cut text, refuses any other `blocked`
    text, and does nothing when the row holds none (safe to ask twice). The Log line carries the
    cut report's `resolved` when a report file is given."""
    row = slice_row(state, slice_id)
    old = row["blocked"]
    if not old:
        return {"id": slice_id, "cleared": "", "log": None}
    if not cut_text_held(old):
        raise RoadmapError(
            f"slice {slice_id} is blocked: {old}. cut --clear clears only a cut text; once the cause is gone,"
            f" clear it with: set slice {slice_id} blocked="
        )
    resolved = ""
    if report_text is not None:
        report = parse_report(report_text, "cut")
        if report["slice"] != slice_id:
            raise RoadmapError(f"the cut report is for slice {report['slice']!r}, not {slice_id!r}")
        resolved = report["resolved"].strip()
    row["blocked"] = ""
    line = f"cut {slice_id}: cleared" + (f" (resolved: {resolved})" if resolved and resolved.lower() != "none" else "")
    _cut_save(state, line, now)
    return {"id": slice_id, "cleared": old, "log": line}


def _cut_problems(check: dict[str, Any]) -> list[str]:
    """What `cut-check` found that keeps a cut from being ok, one phrase each, paths included."""
    return [
        text for present, text in (
            (check["in_progress"], "a merge is in progress"),
            (check["unmerged"], f"unmerged paths: {', '.join(check['unmerged'][:10])}"),
            (check["remaining"], f"not yet merged: {', '.join(check['remaining'])}"),
            (check["markers"], f"a conflict marker is left in: {', '.join(check['markers'][:10])}"),
            (check["dirty"], f"the tree is not clean: {', '.join(check['dirty'][:10])}"),
        ) if present
    ]


def cut_stop(
    state: State, root: Path, slice_id: str, use_gh: bool = True, now: datetime | None = None,
) -> dict[str, Any]:
    """`cut <id> --stop`: `cut-check` is not `ok` for a reason no agent can fix (a dirty tree with
    nothing in progress, a committed marker, a merge still in progress after the abort). The row's
    `blocked` becomes `cut stopped: <reason>; owner: user`, the reason being `cut-check`'s own
    findings, paths included, written here and never through a shell line; any cut text the row held
    is replaced. It is an ordinary `blocked` row, the owner's. Refused when `cut-check` is `ok`."""
    row = _cut_row(state, slice_id)
    check = cut_check(state, root, slice_id, use_gh=use_gh)
    problems = _cut_problems(check)
    if check["ok"] or not problems:
        raise RoadmapError(f"slice {slice_id}: cut-check is ok, there is nothing to stop")
    text = cut_stopped_text("; ".join(problems))
    row["blocked"] = text
    line = f"cut {slice_id}: stopped: {cut_stopped_of(text)}"
    _cut_save(state, line, now)
    return {"id": slice_id, "blocked": text, "reason": cut_stopped_of(text), "log": line}


def cut_done(
    state: State, root: Path, slice_id: str, use_gh: bool = True, now: datetime | None = None,
) -> dict[str, Any]:
    """`cut <id> --done`: `base-sha` moves to the head (the cut tip), so the field keeps its meaning
    (the branch descends from it; a head equal to it is a slice with no work yet) and the board stops
    counting the dependencies' commits. Only when `cut-check` is `ok` and every commit on the
    first-parent line from the old `base-sha` to the head is a merge of one of the slice's
    dependencies, so it is safe to ask twice and never swallows a lead's work. On an `ok` check it
    also empties whichever cut text the row holds (`cut: resolving` or `cut conflict:`), in the same
    save, so an agent that committed the merge and died leaves no block behind. Otherwise it says why
    in `reason` and leaves `base-sha` as it was (`declined`); with an `ok` check that is an ordinary
    commit between, and it logs the reason; with a check that is not `ok` (`check_ok` false) it
    changes nothing and the caller runs `cut <id> --stop`. A head already at `base-sha` is no decline."""
    row = slice_row(state, slice_id)
    by_id = {item["id"]: item for item in gather_status(root, state.slug, None, use_gh=use_gh)["slices"]}
    check = cut_check(state, root, slice_id, by_id=by_id)
    worktree, base, head = Path(check["worktree"]), row["base-sha"], check["tip"]
    held = row["blocked"] if cut_of(row["blocked"]) is not None else ""

    def result(moved: bool, declined: bool, reason: str, line: str | None = None) -> dict[str, Any]:
        return {
            "id": slice_id, "moved": moved, "declined": declined, "check_ok": check["ok"], "reason": reason,
            "base_sha": row["base-sha"], "tip": head, "cleared": held if check["ok"] else "", "log": line,
        }

    problems = _cut_problems(check)
    if problems:
        return result(False, True, "cut-check is not ok: " + "; ".join(problems))

    def settle(declined: bool, reason: str, moved_line: str | None = None) -> dict[str, Any]:
        """An `ok` check: one save when anything changes (a moved base-sha, a cut text, a declined reason)."""
        if moved_line is None and not declined and not held:
            return result(False, False, reason)
        if moved_line is not None:
            line = moved_line
        elif declined:
            line = f"cut {slice_id}: base-sha {base[:12] or 'none'} kept, {reason}"
        else:
            line = f"cut {slice_id}: cleared"
        if held:
            row["blocked"] = ""
            line += ", cleared the cut text"
        _cut_save(state, line, now)
        return result(moved_line is not None, declined, reason, line)

    if not base:
        return settle(True, "the row has no base-sha")
    if base == head:
        return settle(False, "base-sha is already the head")
    if not gs._is_ancestor(base, head, worktree):
        return settle(True, f"the branch does not descend from base-sha {base[:12]}")
    dependencies = [by_id.get(d, {}).get("branch") or f"feature/{d}" for d in split_list(row["depends-on"])]
    listing = gs._git_out(["rev-list", "--first-parent", "--parents", f"{base}..{head}"], worktree) or ""
    for entry in listing.splitlines():
        commit, *parents = entry.split()
        if len(parents) < 2 or not any(
            gs._is_ancestor(parents[1], f"refs/heads/{dep}", worktree) for dep in dependencies
        ):
            return settle(True, f"commit {commit[:12]} between base-sha and the head is no merge of a dependency")
    row["base-sha"] = head
    done = settle(False, "", f"cut {slice_id}: done, base-sha {base[:12]} to {head[:12]}")
    return {**done, "was": base}


# --------------------------------------------------------------------------
# the agent record: `agent start|end|busy`, and the `agents` list every reader shares
# --------------------------------------------------------------------------
# A lead keeps its row. Every other agent the run starts (a planner, the integrator, the librarian,
# the cut agent, merge-forward) has a record in the Log: one start line and, when it reports, one
# end line, each written only by `agent start` / `agent end`. The Log's order decides: a record is
# its name's last start, it is open until an end line for that attempt follows, and an end line of
# an older attempt closes nothing. The attempt counts this name's starts since the last
# `tune round` line (a round reuses wave numbers). The folder an agent works in is never logged:
# the script computes it from the role and the subject (`agent_folder`).

AGENT_ROLES = ("planner", "integrator", "librarian", "cut", "merge-forward")
AGENT_CAUSES = ("dead", "no-report", "limit")  # why a start is a restart; `limit` is not counted
AGENT_OUTCOMES = ("done", "blocked", "no-report", "limit")  # `limit`: it died on a usage limit, no report
AGENT_LIMIT_FROM_REFUSAL = (
    "agent end: --outcome limit takes no --from (an agent that died on a usage limit left no report); nothing changed"
)
AGENT_PREFIXES = {
    "planner": "plan-", "cut": "cut-", "merge-forward": "mf-", "integrator": "integrator-w", "librarian": "librarian-w",
}
AGENT_WAVE_ROLES = ("integrator", "librarian")  # their subject is a wave number, the others' a slice id
AGENT_NAME = r"([a-z0-9][a-z0-9-]{0,62})"
AGENT_START_LOG_RE = re.compile(
    LOG_STAMP + r"agent " + AGENT_NAME + r" started: role=(" + "|".join(AGENT_ROLES) + r") attempt=(\d+)"
    r"(?: cause=(" + "|".join(AGENT_CAUSES) + r"))?$"
)
AGENT_END_LOG_RE = re.compile(
    LOG_STAMP + r"agent " + AGENT_NAME + r" ended: outcome=(" + "|".join(AGENT_OUTCOMES) + r") attempt=(\d+)"
    r"(?: report: (\S.*))?$"
)
TUNE_ROUND_LOG_RE = re.compile(LOG_STAMP + r"tune round \d+$")
# the end line an integrator's blocked wave had before `agent end`: still read, never written
WAVE_BLOCKED_LOG_RE = re.compile(LOG_STAMP + r"wave ([1-9]\d*) integration blocked: (\S.*)$")
AGENT_REPORT_KINDS = {  # the closing report each role ends with (merge-forward ends with a lead report)
    "planner": "planner", "integrator": "integrator", "librarian": "librarian", "cut": "cut", "merge-forward": "lead",
}
AGENT_REPORT_MAX = 300  # a report text in an end line: one line of at most this many characters (longer: cut)
AGENT_BUSY_MAX = 120  # minutes a hold may last at most
AGENT_HOLD_VERSION = 1
EXTEND_MAX_MIN = 60  # minutes one watchdog extension lasts at most
EXTENSIONS_MAX = 2  # extensions per silent stretch
AGENT_EXTENSION_VERSION = 1
ACTIVITY_WINDOW_MIN = 15  # an agent's own output this recent is extended instead of stopped
ACTIVITY_TAIL_BYTES = 256 * 1024  # what is read of an activity file, from its end


def agent_name(role: str, subject: str) -> str:
    """The name an agent of `role` working on `subject` (a slice id, or a wave number) always has."""
    if role not in AGENT_ROLES:
        raise RoadmapError(f"agent: role must be one of {', '.join(AGENT_ROLES)}, not {role!r}")
    if role in AGENT_WAVE_ROLES:
        if not (subject.isascii() and subject.isdigit()) or int(subject) < 1:
            raise RoadmapError(f"agent: the subject of an {role} is a wave number (1 or more), not {subject!r}")
        return f"{AGENT_PREFIXES[role]}{int(subject)}"
    return f"{AGENT_PREFIXES[role]}{validate_id(subject)}"


def agent_subject(role: str, name: str) -> str | None:
    """The subject a name carries for `role`, or None when the name is not that role's form."""
    prefix = AGENT_PREFIXES.get(role)
    if prefix is None or not name.startswith(prefix):
        return None
    rest = name[len(prefix):]
    if role in AGENT_WAVE_ROLES:
        return rest if rest.isascii() and rest.isdigit() and int(rest) >= 1 and str(int(rest)) == rest else None
    return rest if ID_RE.match(rest) else None


def _minute_iso(stamp: str) -> str:
    """A Log stamp (`YYYY-MM-DD HH:MM`) in the form of a row's `started` (`YYYY-MM-DDTHH:MM`)."""
    return stamp.replace(" ", "T")


def agent_records(state: State) -> dict[str, dict[str, Any]]:
    """Each name's current record, by the Log's order: `{name, role, subject, attempt, since, cause,
    open, outcome, report, restarts, wait_until}` (`restarts`: the starts with `cause=dead` or `no-report` since the last start without a cause: the current
    restart chain; `wait_until`: for an end with `outcome=limit`, its stamp plus PAUSE_LIMIT_MIN in the
    form of `since`, else None), in the order of the names' last starts. `attempt` is read here, from the
    starts counted since the last `tune round` line (a start with `cause=limit` is not counted); the
    number a line carries is never trusted. A line whose name is not its role's form is ignored."""
    records: dict[str, dict[str, Any]] = {}
    counted: dict[str, int] = {}
    restarts: dict[str, int] = {}
    for line in _log_lines(state):
        if TUNE_ROUND_LOG_RE.match(line):
            records.clear()
            counted.clear()
            restarts.clear()
            continue
        started = AGENT_START_LOG_RE.match(line)
        if started is not None:
            stamp, name, role, _line_attempt, cause = started.groups()
            subject = agent_subject(role, name)
            if subject is None:
                continue
            records.pop(name, None)
            counted[name] = max(counted.get(name, 0), 1) if cause == "limit" else counted.get(name, 0) + 1
            if cause in ("dead", "no-report"):  # the restarts the run counts, read from the Log by a fresh session too
                restarts[name] = restarts.get(name, 0) + 1
            elif cause is None:  # a plain start (a rerun, a re-integrated wave) begins a new chain; `limit` keeps it
                restarts[name] = 0
            records[name] = {
                "name": name, "role": role, "subject": subject, "attempt": counted[name], "since": _minute_iso(stamp),
                "cause": cause or "", "open": True, "outcome": "", "report": "", "restarts": restarts.get(name, 0),
                "wait_until": None,
            }
            continue
        ended = AGENT_END_LOG_RE.match(line)
        if ended is not None:
            stamp, name, outcome, attempt, report = ended.groups()
            record = records.get(name)
            if record is not None and record["open"] and record["attempt"] == int(attempt):
                record.update(open=False, outcome=outcome, report=report or "")
                if outcome == "limit":
                    try:
                        ended_at = datetime.strptime(stamp, "%Y-%m-%d %H:%M")
                        record["wait_until"] = (ended_at + timedelta(minutes=PAUSE_LIMIT_MIN)).strftime(MINUTE_FORMAT)
                    except (ValueError, OverflowError):  # a stamp no clock has: no wait is known
                        record["wait_until"] = None
            continue
        blocked = WAVE_BLOCKED_LOG_RE.match(line)
        if blocked is not None:  # the old free line: the wave's integrator ended, blocked
            record = records.get(f"{AGENT_PREFIXES['integrator']}{int(blocked.group(2))}")
            if record is not None and record["open"]:
                record.update(open=False, outcome="blocked", report=blocked.group(3))
    return records


def agent_folder(state: State, role: str, subject: str) -> Path:
    """Where an agent works, computed and never logged: the integrator in the integration worktree of
    the header wave, the cut agent and merge-forward in the slice's worktree, the librarian in home's
    wiki, a planner in home (its own files are `planner_files`). RoadmapError when there is none."""
    home = Path(state.header["home"])
    if role == "integrator":
        return Path(integration_target(state, home)["worktree"])
    if role in ("cut", "merge-forward"):
        worktree = slice_row(state, subject)["worktree"]
        if not worktree:
            raise RoadmapError(f"slice {subject} has no worktree")
        return Path(worktree)
    if role == "librarian":
        return home / WIKI_DIR
    if role == "planner":
        return home
    raise RoadmapError(f"agent: role must be one of {', '.join(AGENT_ROLES)}, not {role!r}")


def planner_files(home: Path, slice_id: str, day: str) -> tuple[Path, Path]:
    """The spec and the plan a planner given `day` writes (the day it was started)."""
    return home / "docs" / "specs" / f"{day}-{slice_id}-design.md", home / "docs" / "plans" / f"{day}-{slice_id}.md"


def agent_watch_key(name: str, attempt: int) -> str:
    """The key of an agent's record in the watch file (the watcher, task 2, uses it): a new attempt
    starts clean, its predecessor's stage and print time are not its own."""
    return f"agent:{name}:{attempt}"


def planner_day(state: State, slice_id: str) -> date | None:
    """The day (local) a planner's open `agent` record was started on, or None without one. The
    two files the planner was given are named for that day, across midnight too."""
    record = agent_records(state).get(agent_name("planner", slice_id))
    if record is None or not record["open"]:
        return None
    return date(*(int(part) for part in record["since"][:10].split("-")))


def codex_record_path(home: Path, slug: str, slice_id: str) -> Path:
    """Beside the watch file: where `codex run` notes its `--out` file, so the watcher can see a
    planner's Codex output (it lives in the planner's scratchpad, which only the planner knows)."""
    watch = watch_state_path(home, slug)
    return watch.with_name(f"{watch.stem}.codex-{slice_id}.json")


def codex_record_write(
    home: Path, slug: str, slice_id: str, out: Path, now: float | None = None, **fields: Any
) -> None:
    """Best effort: a record that cannot be written is no reason to stop the review. `fields` are the
    attempt's own (`job`, `started`, `limit_min`, `outcome`, `reason`, `minutes`)."""
    try:
        record = {"out": out.as_posix(), "written": time.time() if now is None else now, **fields}
        _write_watch_file(codex_record_path(home, slug, slice_id), json.dumps(record))
    except OSError:
        pass


def codex_record_read(home: Path, slug: str, slice_id: str) -> dict[str, Any]:
    """The slice's record, or {} when it is missing or cannot be read."""
    try:
        data = json.loads(codex_record_path(home, slug, slice_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def codex_record_files(home: Path, slug: str, slice_id: str) -> list[Path]:
    """The record the last `codex run` for this slice left, the Codex output file it named and that
    file's prompt file."""
    path = codex_record_path(home, slug, slice_id)
    try:
        out = Path(str(json.loads(path.read_text(encoding="utf-8"))["out"]))
    except (OSError, ValueError, KeyError, TypeError):
        return []
    return [path, out, Path(f"{out}.prompt.md")]


def _file_stamps(paths: list[Path]) -> list[float]:
    stamps: list[float] = []
    for path in paths:
        try:
            stamps.append(path.stat().st_mtime)
        except OSError:
            pass
    return stamps


def agent_signs(state: State, record: dict[str, Any], clock: float, since: float | None) -> list[float] | None:
    """An agent's signs of life, each owned by that agent while this attempt runs and dated at or after
    `since` (its start): the integrator and the cut agent in their worktree, merge-forward in the slice
    worktree (commits and dirty, staged and unmerged paths); a planner in the two files it was given (the
    day of its start) and its Codex files; the librarian in the wiki's pages in home. Home's commits, the
    checklists a merge brought in and the compile lock never count. None while an `agent busy` hold
    is ahead (the age is 0); a hold's end counts as a stamp once it has passed."""
    role, subject, name = record["role"], record["subject"], record["name"]
    home = Path(state.header["home"])
    stamps: list[float] = [since] if since is not None else []
    try:
        if role in ("integrator", "cut", "merge-forward"):
            stamps.extend(folder_signs(agent_folder(state, role, subject), since))
        elif role == "planner":
            day = record["since"][:10] if record["since"] else date.today().isoformat()
            files = [*planner_files(home, subject, day), *codex_record_files(home, state.slug, subject)]
            stamps.extend(stamp for stamp in _file_stamps(files) if since is None or stamp >= since)
        elif role == "librarian":
            pages: list[Path] = []
            for folder in WIKI_PAGE_DIRS:
                pages.extend((home / WIKI_DIR / folder).rglob("*.md"))
            stamps.extend(stamp for stamp in _file_stamps(pages) if since is None or stamp >= since)
    except (RoadmapError, gs.GitStateError, OSError):  # no worktree, no integration branch: nothing to look at
        pass
    try:
        hold = read_agent_hold_times(agent_hold_path(home, state.slug, name))
    except (gs.GitStateError, OSError):  # home is gone: no watch folder to key by
        hold = None
    if hold is not None and (since is None or hold[0] >= since):
        if clock < hold[1]:
            return None
        stamps.append(hold[1])
    return stamps


def agent_age(state: State, record: dict[str, Any], clock: float) -> int | None:
    """Minutes since the agent's last sign of life; 0 while a hold is ahead; None with no stamp
    (a planner known only from its row has no start to count from)."""
    since = _minute_stamp(record["since"]) if record["since"] else None
    stamps = agent_signs(state, record, clock, since)
    return 0 if stamps is None else minutes_since(stamps, clock)


def agent_start(
    state: State, role: str, subject: str, name: str | None = None, cause: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """`agent start <name> --role <role> --subject <id or wave> [--cause dead|no-report|limit]`: one
    Log line, `agent <name> started: role=<role> attempt=<n>` (and ` cause=<cause>` for a restart).
    The name must be the one the role and subject give; a slice subject must be a slice of the roadmap.
    A restart with `cause=limit` (a usage-limit death) keeps the attempt number: it is not counted."""
    expected = agent_name(role, subject)
    if name is not None and name != expected:
        raise RoadmapError(f"agent start: the name of the {role} for {subject} is {expected}, not {name}")
    if role not in AGENT_WAVE_ROLES:
        slice_row(state, subject)
    if cause is not None and cause not in AGENT_CAUSES:
        raise RoadmapError(f"agent start: cause must be one of {', '.join(AGENT_CAUSES)}")
    previous = agent_records(state).get(expected)
    last = previous["attempt"] if previous else 0
    attempt = max(last, 1) if cause == "limit" else last + 1
    line = f"agent {expected} started: role={role} attempt={attempt}" + (f" cause={cause}" if cause else "")
    append_log(state, line, now)
    return {"name": expected, "role": role, "subject": subject, "attempt": attempt, "counted": cause != "limit", "log": line}


def agent_report_text(role: str, file_text: str) -> str:
    """What an agent's own report file says went wrong, read by `parse_report`: its `concerns`; a
    librarian's `collisions`, and, when `status` is blocked and there are none, its `skipped` notes.
    "" for `none`. RoadmapError when the file is no report of the role's shape."""
    report = parse_report(file_text, AGENT_REPORT_KINDS[role])
    if role == "librarian":
        value = report["collisions"].strip()
        if value.lower() in ("", "none") and report["status"] == "blocked":
            value = "; ".join(
                f"{item['note']} ({item['reason']})" if item["reason"] else item["note"] for item in report.get("skipped", [])
            )
    else:
        value = report["concerns"].strip()
    return "" if value.lower() == "none" else value


def neutralise_report_text(text: str) -> str:
    """A real report is stored, never refused for what it says: `status=` becomes `status =` and a removal
    record's words `removed worktree` become `removed-worktree`, so no reader of the Log takes the line for
    a close date or a removal; a text over AGENT_REPORT_MAX characters is cut there and ends in `...`."""
    text = " ".join(text.split()).replace("status=", "status =").replace("removed worktree", "removed-worktree")
    return text if len(text) <= AGENT_REPORT_MAX else text[: AGENT_REPORT_MAX - 3].rstrip() + "..."


def agent_end(
    state: State, name: str, outcome: str, report_file: str | None = None, attempt: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """`agent end <name> --outcome done|blocked|no-report|limit [--from <file>]`: one Log line,
    `agent <name> ended: outcome=<o> attempt=<n>` and, when a report text is given, ` report: <text>`.
    `report_file` is the text of the agent's own report file (never a shell line): the line carries its
    `concerns` (`agent_report_text`), neutralised and cut to AGENT_REPORT_MAX characters
    (`neutralise_report_text`: stored, never refused); `none` writes no report part, and a file that is no report of the role's shape is refused. The attempt is the name's current one; an older `--attempt` is written
    and closes nothing. Refused: a name with no record, an attempt that is not one of this name's, and a
    second end for an attempt that has ended, and `limit` with a report file (an agent that died on a usage
    limit left none; its record's `wait_until` says when it may start again)."""
    if outcome not in AGENT_OUTCOMES:
        raise RoadmapError(f"agent end: outcome must be one of {', '.join(AGENT_OUTCOMES)}")
    if outcome == "limit" and report_file is not None:
        raise RoadmapError(AGENT_LIMIT_FROM_REFUSAL)
    record = agent_records(state).get(name)
    if record is None:
        raise RoadmapError(f"agent end: no record for {name}: `agent start` writes it")
    number = record["attempt"] if attempt is None else attempt
    if not 1 <= number <= record["attempt"]:
        raise RoadmapError(f"agent end: {name} has attempts 1 to {record['attempt']}, not {number}")
    if number == record["attempt"] and not record["open"]:
        raise RoadmapError(f"agent end: attempt {number} of {name} has ended already ({record['outcome']})")
    text = ""
    if report_file is not None:
        text = neutralise_report_text(agent_report_text(record["role"], report_file))
        if text:
            text = check_free_value(text, "agent end")
    line = f"agent {name} ended: outcome={outcome} attempt={number}" + (f" report: {text}" if text else "")
    append_log(state, line, now)
    return {
        "name": name, "role": record["role"], "subject": record["subject"], "attempt": number, "outcome": outcome,
        "closed": number == record["attempt"], "log": line,
    }


def _record_moved_on(state: State, record: dict[str, Any], statuses: dict[str, str], header_wave: int) -> bool:
    """An open record whose subject no longer needs its agent: a planner's slice that is no longer `triaged`
    (planned, adopted by `plan-check`, blocked; except a slice whose early plan has no verdict yet: its re-check
    agent runs under the planner's name on a planned slice), an integrator's or librarian's wave that is not the header's.
    The header wave advances only after the wave's compile (run §13 after §12), so a running librarian or
    integrator is never moved on. A crash or a compaction before `agent end` leaves such a record: it is not an
    agent that runs, and it must not age to `dead` or keep the run awake."""
    if record["role"] == "planner":
        return statuses.get(record["subject"]) != "triaged" and not recheck_due(state, record["subject"])
    if record["role"] in AGENT_WAVE_ROLES:
        return int(record["subject"]) != header_wave
    return False


def gather_agents(
    state: State, statuses: dict[str, str], watcher_live: bool, clock: float | None = None,
    lead_ages: dict[str, int | None] | None = None, lease_written: float | None = None,
    lead_helpers: dict[str, list[dict[str, str]]] | None = None,
) -> list[dict[str, Any]]:
    """The payload's `agents`: every agent that runs now, each `{name, role, subject, attempt, since,
    age, stage, lost, restarts}` (`restarts`: a lead's relaunches, an agent's `dead` and `no-report` restarts).
    A lead's entry also carries `helpers`: the implementers and reviewer its checklist shows running. Leads come from their rows (`building`, with a `lead-id`), planners from a
    `plan-<id>` lead-id on a `triaged` row (no start time is written for them), the rest from the
    Log's open records. `age` is the minutes since the last sign of life: a lead's from `lead_ages` (the
    slice's `age_min`), the others' from `agent_age`. `stage` (`stale`, `dead`) is the watcher's (task 2)
    and stays "". `lost`: no live watcher owns the session, outside the grace after the start
    (`lease_grace`, with `lease_written`, the lease's last write). A lead is lost by that rule. An agent
    of the Log is lost only while the roadmap runs (`running`, `tuning`): no watcher is expected before
    that, in planning. A planner known only from its row has no start to count a grace from, and is never lost.
    An agent whose record ended `limit` waits for its restart: its entry also carries `wait_until` (the end
    plus PAUSE_LIMIT_MIN), with `age` None, never `lost`; the watcher never ages it. No other entry has the key."""
    entries: list[dict[str, Any]] = []
    now = time.time() if clock is None else clock
    lease = {"written": lease_written} if lease_written is not None else None

    def lost_since(since: str | None) -> bool:
        stamp = _minute_stamp(since) if since else None
        return not watcher_live and not lease_grace(stamp, lease, now)

    runs = state.header["status"] in ("running", "tuning")
    records = agent_records(state)
    header_wave = int(state.header["wave"] or "1")
    for row in state.slices:
        status = statuses.get(row["id"])
        if status == "building" and row["lead-id"]:
            entries.append({
                "name": row["lead-id"], "role": "lead", "subject": row["id"],
                "attempt": 1 + (int(row["relaunches"]) if row["relaunches"].isdigit() else 0),
                "since": row["started"] or None, "age": (lead_ages or {}).get(row["id"]), "stage": "",
                "lost": lost_since(row["started"]),
                "restarts": int(row["relaunches"]) if row["relaunches"].isdigit() else 0,
                "helpers": (lead_helpers or {}).get(row["id"], []),
            })
        elif status == "triaged" and row["lead-id"] == f"plan-{row['id']}":
            record = records.get(row["lead-id"])
            # an open record, or one waiting out a usage limit, below says more (since, attempt)
            if record is None or not (record["open"] or record["outcome"] == "limit"):
                row_record = {"name": row["lead-id"], "role": "planner", "subject": row["id"], "since": ""}
                entries.append({
                    "name": row["lead-id"], "role": "planner", "subject": row["id"], "attempt": 1,
                    "since": None, "age": agent_age(state, row_record, now), "stage": "", "lost": False, "restarts": 0,
                })
    for record in records.values():
        if _record_moved_on(state, record, statuses, header_wave):
            continue
        if record["open"]:
            entries.append({
                "name": record["name"], "role": record["role"], "subject": record["subject"],
                "attempt": record["attempt"], "since": record["since"], "age": agent_age(state, record, now),
                "stage": "", "lost": runs and lost_since(record["since"]), "restarts": record["restarts"],
            })
        elif record["outcome"] == "limit":  # no agent runs: it waits for its restart (`--cause limit`)
            entries.append({
                "name": record["name"], "role": record["role"], "subject": record["subject"],
                "attempt": record["attempt"], "since": record["since"], "age": None,
                "stage": "", "lost": False, "restarts": record["restarts"], "wait_until": record["wait_until"],
            })
    return entries


# `agent busy`: a hold for an agent with no checklist (a long check run writes only ignored files)

def agent_hold_path(home: Path, slug: str, name: str) -> Path:
    """Beside the watch file, keyed like it by the owning home's git common folder and the slug (one
    file per agent, so two holds never write one file): `roadmap-watch-<key>-<slug>.hold-<name>.json`."""
    watch = watch_state_path(home, slug)
    return watch.with_name(f"{watch.stem}.hold-{name}.json")


def read_agent_hold_times(path: Path) -> tuple[float, float] | None:
    """`(set, until)` in epoch seconds, or None when the file is missing or cannot be parsed."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("version") != AGENT_HOLD_VERSION:
        return None
    found: list[float] = []
    for key in ("set", "until"):
        value = data.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            return None
        found.append(float(value))
    return found[0], found[1]


def read_agent_hold(path: Path) -> float | None:
    """The hold's end (epoch seconds), or None when the file is missing or cannot be parsed."""
    times = read_agent_hold_times(path)
    return times[1] if times else None


def agent_busy_minutes(value: str) -> int:
    """A whole number of minutes, 1 to AGENT_BUSY_MAX, or RoadmapError."""
    if not (value.isascii() and value.isdigit()) or not 1 <= int(value) <= AGENT_BUSY_MAX:
        raise RoadmapError(f"agent busy: --for is a whole number of minutes from 1 to {AGENT_BUSY_MAX}, not {value!r}")
    return int(value)


def agent_busy_home(cwd: Path, slug: str) -> Path:
    """The home of the roadmap `slug`, from any checkout of any repository: the registry's entry for
    the slug (the repository of `cwd` first when several roadmaps share the slug), else this
    checkout's own state file."""
    slug = validate_id(slug)
    entries = [entry for entry in registry_list() if entry.get("slug") == slug]
    if len(entries) > 1:
        try:
            mine = _main_repo_name(_root(cwd))
        except (RoadmapError, OSError):
            mine = ""
        entries = [entry for entry in entries if entry.get("repo") == mine] or entries
    homes = list(dict.fromkeys(str(entry["home"]) for entry in entries))
    if len(homes) > 1:
        raise RoadmapError(f"agent busy: several roadmaps are named {slug} ({', '.join(homes)}); run it from the one's checkout")
    if homes:
        return Path(homes[0])
    try:
        state = load_state(_root(cwd), slug)
    except (RoadmapError, OSError, ValueError):
        raise RoadmapError(f"agent busy: no roadmap {slug} is registered on this machine, and none is in this checkout") from None
    if not Path(state.header["home"]).is_dir():
        raise RoadmapError(f"agent busy: the home of roadmap {slug} ({state.header['home']}) is missing")
    return Path(state.header["home"])


def agent_busy(cwd: Path, name: str, minutes: str, slug: str, now: float | None = None) -> dict[str, Any]:
    """`agent busy <name> --for <minutes> --slug <slug>`: the agent holds its watch for `minutes`
    (a whole number, at most AGENT_BUSY_MAX; the end is computed here, never given). The hold is a file in
    the system temp folder beside the owning home's watch file; nothing is written in any worktree."""
    if not re.fullmatch(AGENT_NAME, name):
        raise RoadmapError(f"agent busy: {name!r} is not an agent name")
    count = agent_busy_minutes(minutes)
    home = agent_busy_home(cwd, slug)
    state = load_state(home, slug)  # the roadmap must exist where the registry says
    clock = time.time() if now is None else now
    path = agent_hold_path(home, state.slug, name)
    until = clock + count * 60
    _write_watch_file(path, json.dumps({"version": AGENT_HOLD_VERSION, "name": name, "until": until, "set": clock}))
    return {"name": name, "slug": state.slug, "minutes": count, "until": until, "hold": path.as_posix()}


# `agent extend`: bounded extra time for a silent agent. It never changes the agent's age: while it runs
# the watcher says nothing about the agent and the kill is refused

def agent_extension_path(home: Path, slug: str, name: str) -> Path:
    """Beside the hold (`agent_hold_path`): `roadmap-watch-<key>-<slug>.extend-<name>.json`."""
    watch = watch_state_path(home, slug)
    return watch.with_name(f"{watch.stem}.extend-{name}.json")


def read_agent_grants(path: Path) -> list[dict[str, Any]]:
    """The file's grants, `[{set, until, by}]`; [] when it is missing or cannot be parsed. No grant ends
    later than EXTEND_MAX_MIN after its start, whatever the file says."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, dict) or data.get("version") != AGENT_EXTENSION_VERSION or not isinstance(data.get("grants"), list):
        return []
    grants: list[dict[str, Any]] = []
    for grant in data["grants"]:
        given = _lease_seconds(grant.get("set")) if isinstance(grant, dict) else None
        until = _lease_seconds(grant.get("until")) if isinstance(grant, dict) else None
        if given is None or until is None:
            return []
        grants.append({"set": given, "until": min(until, given + EXTEND_MAX_MIN * 60), "by": str(grant.get("by", ""))})
    return grants


def silent_age(state: State, name: str, clock: float) -> int | None:
    """The age the watchdog counts for a running agent: `lead-<id>` from its row, any other name from its
    open record. RoadmapError for a name that is neither."""
    for row in state.slices:
        if name == f"lead-{row['id']}" and row["lead-id"] and row["worktree"]:
            return heartbeat_age(Path(row["worktree"]), row["id"], now=clock, started=row["started"])
    record = agent_records(state).get(name)
    if record is None or not record["open"]:
        raise RoadmapError(f"agent: {name!r} is neither a slice's lead nor an agent with an open record")
    return agent_age(state, record, clock)


def _stretch_grants(path: Path, age: int | None, clock: float) -> list[dict[str, Any]]:
    """The grants given since the last sign of life (`age` minutes before `clock`, a whole number: one
    minute of tolerance). An older grant belongs to an earlier silent stretch, or to a predecessor."""
    if age is None:
        return []
    last_sign = clock - age * 60
    return [grant for grant in read_agent_grants(path) if grant["set"] > last_sign - 60]


def extension_until(home: Path, slug: str, name: str, age: int | None, clock: float) -> float | None:
    """The end (epoch seconds) of the extension that runs now, else None."""
    try:
        grants = _stretch_grants(agent_extension_path(home, slug, name), age, clock)
    except (gs.GitStateError, OSError):  # home is gone: no watch folder to key by
        return None
    until = max((grant["until"] for grant in grants), default=0.0)
    return until if until > clock else None


def agent_extend(state: State, name: str, minutes: int, by: str, now: float | None = None) -> dict[str, Any]:
    """`agent extend <name> --for <minutes>`: the agent answered that it needs `minutes` more (`by`
    `reply`), or it was seen at work (`by` `activity`). At most EXTEND_MAX_MIN minutes each and
    EXTENSIONS_MAX per silent stretch. Refused, with nothing written, for an agent that is not silent past
    `stale-after` and once none is left. Writes no state file."""
    if minutes < 1:
        raise RoadmapError(f"agent extend: --for is a whole number of minutes, 1 or more, not {minutes}")
    clock = time.time() if now is None else now
    home = Path(state.header["home"])
    age = silent_age(state, name, clock)  # refuses an unknown name before it reaches a path
    path = agent_extension_path(home, state.slug, name)
    grants = _stretch_grants(path, age, clock)
    count = min(minutes, EXTEND_MAX_MIN)
    reason = ""
    if age is None or age <= parse_duration(state.header["stale-after"]):
        reason = "not silent"
    elif len(grants) >= EXTENSIONS_MAX:
        reason = "no extension left"
    if not reason:
        grants.append({"set": clock, "until": clock + count * 60, "by": by})
        _write_watch_file(path, json.dumps({"version": AGENT_EXTENSION_VERSION, "name": name, "grants": grants}))
    until = max((grant["until"] for grant in grants), default=0.0)
    return {
        "name": name, "granted": not reason, "minutes": 0 if reason else count,
        "until": until if until > clock else None, "used": len(grants), "reason": reason,
    }


# the last check before a kill. Claude Code's activity files are its internal format: extra evidence
# only, so anything missing, unreadable or unknown is no evidence, never an error

def _activity_metas(folder: Path) -> list[tuple[Path, dict[str, Any]]]:
    """Each activity file whose `agent-<id>.meta.json` in `folder` can be read, with that description."""
    found: list[tuple[Path, dict[str, Any]]] = []
    try:
        metas = list(folder.glob("agent-*.meta.json"))
    except OSError:
        return found
    for meta in metas:
        try:
            data = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            found.append((meta.with_name(meta.name[:-len(".meta.json")] + ".jsonl"), data))
    return found


def _activity_files(home: Path, name: str) -> list[Path]:
    """The activity files of every agent started as `name` by a session of `home`, in
    `<config>/projects/<home's path, each other character a hyphen>/<session>/subagents/`. A teammate's is
    `agent-a<name>-<16 hex>.jsonl`; a headless session's is `agent-a<16 hex>.jsonl`, and only the
    `.meta.json` beside it holds the `name`."""
    project = config_dir() / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(home))
    whole = re.compile(rf"agent-a{re.escape(name)}-[0-9a-f]{{16}}\.jsonl")  # never `api-v2` for `api`
    try:
        folders = list(project.glob("*/subagents"))
        found = {path for folder in folders for path in folder.glob("agent-a*.jsonl") if whole.fullmatch(path.name)}
    except OSError:
        return []
    found |= {path for folder in folders for path, meta in _activity_metas(folder) if meta.get("name") == name}
    return sorted(found)


def _helper_files(home: Path, lead: str) -> list[Path]:
    """The activity files of the agents that `lead` started itself. A helper has no name (Claude Code refuses
    one from a teammate): its `.meta.json` names its parent's file in `parentAgentId`."""
    found: list[Path] = []
    for path in _activity_files(home, lead):
        parent = path.stem[len("agent-"):]
        found += [helper for helper, meta in _activity_metas(path.parent) if meta.get("parentAgentId") == parent]
    return found


def _last_output(paths: list[Path], since: float | None) -> float | None:
    """The newest timestamp, at or after `since`, of an `assistant` entry in these files: the agent's own
    output. Never the file's change time and never a `user` entry (the nudge itself arrives as one), nor an
    `assistant` entry that only reports a failed request (`isApiErrorMessage`)."""
    stamps: list[float] = []
    for path in paths:
        try:
            with path.open("rb") as handle:
                start = max(0, handle.seek(0, os.SEEK_END) - ACTIVITY_TAIL_BYTES)
                handle.seek(start)
                lines = handle.read().split(b"\n")
        except OSError:
            continue
        for line in lines[1:] if start else lines:  # a read from the middle starts inside a line
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if not isinstance(entry, dict) or entry.get("type") != "assistant" or entry.get("isApiErrorMessage"):
                continue
            stamp = _iso_stamp(entry["timestamp"]) if isinstance(entry.get("timestamp"), str) else None
            if stamp is not None and (since is None or stamp >= since):
                stamps.append(stamp)
    return max(stamps, default=None)


def last_activity(home: Path, name: str, since: float | None) -> float | None:
    """When the agent `name` last put out something of its own, at or after `since`; None without evidence."""
    return _last_output(_activity_files(home, name), since)


def agent_check(state: State, name: str, now: float | None = None) -> dict[str, Any]:
    """`agent check <name>`: may this agent be stopped for its silence? `alive`: its age is not past twice
    `stale-after`. `extended`: an extension runs, or its own output (for a lead also its helpers', while its
    checklist shows one open) is at most ACTIVITY_WINDOW_MIN old and one extension was left for it. `stop`:
    everything else. Writes no state file."""
    clock = time.time() if now is None else now
    home = Path(state.header["home"])
    age = silent_age(state, name, clock)

    def answer(verdict: str, reason: str, until: float | None = None) -> dict[str, Any]:
        return {"name": name, "verdict": verdict, "age": age, "until": until, "reason": reason}

    if age is None or age <= 2 * parse_duration(state.header["stale-after"]):
        return answer("alive", "not silent past twice stale-after")
    running = extension_until(home, state.slug, name, age, clock)
    if running is not None:
        return answer("extended", "an extension runs", running)
    row = next((row for row in state.slices if name == f"lead-{row['id']}"), None)
    started = row["started"] if row is not None else agent_records(state)[name]["since"]
    seen = [last_activity(home, name, _iso_stamp(started) if started else None)]
    if row is not None:
        helpers = checklist_helpers(Path(row["worktree"]), row["id"], row["started"])
        if helpers:
            first = min((stamp for stamp in (_minute_stamp(item["since"]) for item in helpers) if stamp), default=None)
            seen.append(_last_output(_helper_files(home, name), first))
    latest = max((stamp for stamp in seen if stamp is not None), default=None)
    if latest is None or clock - latest > ACTIVITY_WINDOW_MIN * 60:
        return answer("stop", f"no output of its own in the last {ACTIVITY_WINDOW_MIN} minutes")
    given = agent_extend(state, name, EXTEND_MAX_MIN, "activity", now=clock)
    if not given["granted"]:
        return answer("stop", given["reason"])
    return answer("extended", f"output of its own {max(0, int((clock - latest) // 60))}m ago", given["until"])


# --------------------------------------------------------------------------
# relaunch: the one place a lead's replacement is counted, capped and guarded
# --------------------------------------------------------------------------


def running_in_worktree(snapshot: ProcessSnapshot, worktree: Path) -> list[ProcessInfo]:
    """The build, test and tool processes whose command line names `worktree`, by the match
    `worktrees remove` uses (`processes_to_stop`, no port): this process and its ancestors never
    count, nor an editor, a shell, a terminal or `claude`."""
    protected = _lineage(snapshot, os.getpid()) | {os.getpid(), os.getppid()}
    running, _holders = processes_to_stop(snapshot, worktree, None, protected)
    return running


def launcher_identity(snapshot: ProcessSnapshot | None = None) -> str | None:
    """`<pid>@<start in whole seconds>` of the nearest Claude Code process among this process's
    ancestors: the session that runs this script, the same across a compaction and a `/clear`,
    another for a new process. None when the list cannot be read (`snapshot` None: one is taken),
    when no ancestor is Claude Code, or when its start time cannot be read. A parent listed as
    started after its child is a reused pid, not the parent: the walk stops there."""
    snap = snapshot if snapshot is not None else _process_snapshot(set())
    if snap is None:
        return None
    seen: set[int] = set()
    child = snap.processes.get(os.getpid())
    while child is not None and child.pid not in seen:
        seen.add(child.pid)
        parent = snap.processes.get(child.ppid)
        if parent is None or parent.pid in seen:
            return None
        if parent.started is not None and child.started is not None and parent.started > child.started:
            return None
        if is_claude_code(parent):
            return f"{parent.pid}@{int(parent.started)}" if parent.started is not None else None
        child = parent
    return None


def same_start(a: float, b: float) -> bool:
    """Two start times of one process: within START_TOLERANCE_S seconds of each other."""
    return abs(a - b) <= START_TOLERANCE_S


def same_identity(a: str | None, b: str | None) -> bool:
    """Two `<pid>@<start>` identities of one process: the same pid and `same_start`. False when
    either is None or not of that form (`unknown`)."""
    if a is None or b is None:
        return False
    pid_a, _, start_a = a.partition("@")
    pid_b, _, start_b = b.partition("@")
    if not all(part.isdigit() for part in (pid_a, start_a, pid_b, start_b)):
        return False
    return int(pid_a) == int(pid_b) and same_start(int(start_a), int(start_b))


def launched_by(state: State, slice_id: str) -> tuple[int, int] | None:
    """(pid, start in whole seconds) of the slice's last `lead <id> launched:` line, or None."""
    found: tuple[int, int] | None = None
    for line in state.sections.get("Log", "").splitlines():
        m = LAUNCHED_LOG_RE.match(line.strip())
        if m and m.group(2) == slice_id:
            found = (int(m.group(3)), int(m.group(4)))
    return found


def launcher_of(state: State, slice_id: str, snapshot: ProcessSnapshot | None) -> str | None:
    """Whose lead the slice's is, by its last `launched` line: `this` (this session's process),
    `other` (another Claude Code process with that pid and start time still runs), `gone`; None
    when the slice has no such line (leased by a session with the released skill) or the list
    could not be read (`snapshot` None): nothing rests on a list that was not read."""
    recorded = launched_by(state, slice_id)
    if recorded is None or snapshot is None:
        return None
    pid, start = recorded
    if same_identity(launcher_identity(snapshot), f"{pid}@{start}"):
        return "this"
    info = snapshot.processes.get(pid)
    if info is not None and is_claude_code(info) and info.started is not None and same_start(int(info.started), start):
        return "other"
    return "gone"


def launched(state: State, slice_id: str, snapshot: ProcessSnapshot | None = None) -> dict[str, Any]:
    """`launched <id>`: right after a lead's lease (and each accepted relaunch), write
    `lead <id> launched: by=<identity>`; no line when there is no identity (the row behaves as
    today)."""
    slice_row(state, slice_id)
    identity = launcher_identity(snapshot)
    if identity is not None:
        append_log(state, f"lead {slice_id} launched: by={identity}")
        save_state(state)
    return {"slice": slice_id, "by": identity}


def live_claude_code_in(snapshot: ProcessSnapshot, worktree: Path) -> list[ProcessInfo]:
    """The Claude Code processes, outside this process's lineage, whose command line names
    `worktree` (a headless lead's names it through its launch line): its lead is alive."""
    protected = _lineage(snapshot, os.getpid()) | {os.getpid(), os.getppid()}
    return sorted(
        (info for info in snapshot.processes.values()
         if info.pid not in protected and is_claude_code(info) and _mentions_path(info.cmdline, worktree)),
        key=lambda p: p.pid,
    )


def free_lead_slots(state: State, root: Path, use_gh: bool, now: datetime) -> tuple[int, int, int]:
    """(free, building, concurrency) by the status `dispatch` reads: a paused slice holds no slot, a
    running planner holds one, as in `dispatch`."""
    payload = gather_status(root, state.slug, None, use_gh=use_gh, now=now.timestamp())
    building = payload["counts"]["building"]
    planning = open_planners(state, {item["id"]: item["status"] for item in payload["slices"]})
    return payload["concurrency"] - building - len(planning), building, payload["concurrency"]


def relaunch(
    state: State, root: Path, slice_id: str, cause: str | None = None, pause: str | None = None,
    now: datetime | None = None, snapshot: Callable[[set[int]], ProcessSnapshot | None] | None = None,
    use_gh: bool = True, ended: bool = False,
) -> dict[str, Any]:
    """`relaunch <id> --cause <cause>`: the row's `started` becomes now (the replacement's
    heartbeat clock) and one Log line names the cause; only `stalled` adds to `relaunches`, and a
    third is refused as a stop (`blocked="third relaunch due"`, saved before the refusal). A
    `stalled` relaunch does nothing and says so while `started` is younger than `stale-after`
    (asked twice), answers `extended` and changes nothing while the lead has an extension or gets one for
    its recent output (`agent_check`), and is refused while a process whose command line names the worktree still
    runs (`snapshot`, default `_process_snapshot`; a list that cannot be read skips the check and
    says so; working folders are not seen). That refusal ends once the row's heartbeat age is
    past PROCESS_REFUSAL_STALE_AFTERS times `stale-after`: then it is a stop, `blocked="process
    <name> pid <pid> still runs in the worktree"` saved before the refusal, and nothing is
    stopped. A row paused by `--pause` goes again only once its retry minute has come and a lead
    slot is free, with its own cause, never `stalled`; the accepted relaunch clears the pause.
    `relaunch <id> --pause limit|slot` writes the pause.
    A row blocked by anything but a pause is refused either way: only a person clears a block.
    A `session-end` relaunch is refused, nothing changed, when the row's last `launched` line
    names this session and `ended` (`--ended`: the session's task list shows the lead's task
    ended) is not given, or names another session that still runs; a `session-end` or `limit`
    relaunch is refused while a Claude Code process whose command line names the worktree runs
    (a headless lead that is alive). A leftover test runner or dev server never refuses these
    two, and a row with no `launched` line gets the last check only."""
    if (cause is None) == (pause is None):
        raise RoadmapError("relaunch needs exactly one of --cause or --pause")
    if ended and cause != "session-end":
        raise RoadmapError("--ended goes with --cause session-end")
    if cause is not None and cause not in RELAUNCH_CAUSES:
        raise RoadmapError(f"--cause {cause!r} not in {', '.join(RELAUNCH_CAUSES)}")
    if pause is not None and pause not in PAUSE_KINDS:
        raise RoadmapError(f"--pause {pause!r} not in {', '.join(PAUSE_KINDS)}")
    row = slice_row(state, slice_id)
    instant = now or datetime.now()
    moment = instant.replace(second=0, microsecond=0)
    current = pause_of(row["blocked"])
    if row["blocked"] and current is None:
        raise RoadmapError(
            f"slice {slice_id} is blocked: {row['blocked']}. A relaunch never clears a block; once its cause"
            f" is gone, clear it with: set slice {slice_id} blocked="
        )
    if not is_work(row) or not row["lead-id"] or not row["worktree"]:
        raise RoadmapError(f"slice {slice_id} has no lead to replace (no worktree or lead-id): dispatch it instead")
    relaunches = int(row["relaunches"]) if row["relaunches"].isdigit() else 0
    if pause is not None:
        text = pause_text(pause, moment)
        row["blocked"] = text
        line = f"relaunch {slice_id} {text}"
        append_log(state, line, moment)
        save_state(state)
        return {"id": slice_id, "paused": pause_of(text), "blocked": text, "relaunches": relaunches, "log": line}
    if current is not None:
        if not pause_retry_passed(current, moment):
            raise RoadmapError(
                f"slice {slice_id} stays paused: its usage-limit retry minute {current['retry_after']} has not come"
            )
        if cause == "stalled":  # a paused row draws no watchdog line, so nothing asks for a stall relaunch
            raise RoadmapError(
                f"slice {slice_id} is paused ({row['blocked']}), not stalled: relaunch it with"
                f" --cause {current['cause']} once `status` lists it due; nothing changed"
            )
        free, building, concurrency = free_lead_slots(state, root, use_gh, moment)
        if free <= 0:
            raise RoadmapError(
                f"slice {slice_id} stays paused: no lead slot is free ({building} of {concurrency} building"
                + (f", {concurrency - building - free} planning)" if concurrency - building - free else ")")
            )
    check = "not run: only a stalled relaunch checks for running processes"
    if cause in ("session-end", "limit"):
        snap = (snapshot or _process_snapshot)(set())
        if snap is None:
            check = "skipped: the process list could not be read"
        else:
            whose = launcher_of(state, slice_id, snap) if cause == "session-end" else None
            if whose == "this" and not ended:
                raise RoadmapError(
                    f"slice {slice_id} not relaunched: this session launched its lead, and its task is not"
                    " reported ended: check the task list, then run it again with --ended; nothing changed"
                )
            if whose == "other":
                recorded = launched_by(state, slice_id) or (0, 0)
                raise RoadmapError(
                    f"slice {slice_id} not relaunched: another session that still runs started it (Claude Code"
                    f" pid {recorded[0]}); nothing changed"
                )
            alive = live_claude_code_in(snap, Path(row["worktree"]))
            if alive:
                raise RoadmapError(
                    f"slice {slice_id} not relaunched: Claude Code pid {alive[0].pid} still runs with"
                    f" {row['worktree']} in its command line, so its headless lead is alive; nothing changed"
                )
            check = "clear: no Claude Code process names the worktree"
    if cause == "stalled":
        started = _iso_stamp(row["started"]) if row["started"] else None
        stale_after = parse_duration(state.header["stale-after"])
        if started is not None and (moment.timestamp() - started) // 60 < stale_after:
            return {
                "id": slice_id, "cause": cause, "relaunched": False, "done_already": True,
                "started": row["started"], "relaunches": relaunches,
                "note": f"slice {slice_id} was relaunched already at {row['started']}, less than {stale_after}m ago;"
                        " nothing changed",
            }
        # the last check before a kill, on the unrounded time: rounded down, the age could be a minute under
        # the one the watcher printed. A row not past twice `stale-after` (`alive`) goes on as asked
        last_check = agent_check(state, f"lead-{slice_id}", now=instant.timestamp())
        if last_check["verdict"] == "extended":
            return {
                "id": slice_id, "cause": cause, "relaunched": False, "done_already": False, "extended": True,
                "until": last_check["until"], "relaunches": relaunches,
                "note": f"the lead of {slice_id} has more time ({last_check['reason']}); nothing changed",
            }
        snap = (snapshot or _process_snapshot)(set())
        if snap is None:
            check = "skipped: the process list could not be read"
        else:
            running = running_in_worktree(snap, Path(row["worktree"]))
            if running:
                named = ", ".join(f"{info.name or 'process'} pid {info.pid}" for info in running)
                age = heartbeat_age(Path(row["worktree"]), slice_id, now=moment.timestamp(), started=row["started"])
                if age is not None and age > PROCESS_REFUSAL_STALE_AFTERS * stale_after:
                    # the refusal has an end: a stop with an owner, and nothing is killed
                    first = running[0]
                    name = re.sub(r"[|\r\n]+", " ", first.name or "process").strip() or "process"
                    row["blocked"] = f"process {name} pid {first.pid} still runs in the worktree"
                    append_log(state, f"relaunch {slice_id} refused: {row['blocked']}", moment)
                    save_state(state)
                    raise RoadmapError(
                        f"slice {slice_id} not relaunched: {named} still runs in {row['worktree']} and its heartbeat"
                        f" is {age}m old, past {PROCESS_REFUSAL_STALE_AFTERS} times stale-after ({stale_after}m)."
                        f' It is a stop (§15): blocked="{row["blocked"]}" is written; nothing was stopped.'
                    )
                raise RoadmapError(
                    f"slice {slice_id} not relaunched: {named} still runs in {row['worktree']}, so its lead may be"
                    " alive; nothing changed. Leave the slice as it is until its next dead line."
                )
            check = "clear: no build, test or tool command line names the worktree (working folders are not checked)"
        if relaunches >= STALLED_RELAUNCHES_MAX:
            row["blocked"] = THIRD_RELAUNCH_TEXT
            append_log(state, f"relaunch {slice_id} refused: {THIRD_RELAUNCH_TEXT}", moment)
            save_state(state)
            raise RoadmapError(
                f"slice {slice_id} not relaunched: it was relaunched {relaunches} times for a stall, and a third"
                f' relaunch is never done. It is a stop (§15): blocked="{THIRD_RELAUNCH_TEXT}" is written.'
            )
        relaunches += 1
        row["relaunches"] = str(relaunches)
    row["started"] = moment.strftime(MINUTE_FORMAT)
    cleared = row["blocked"]
    row["blocked"] = ""
    line = f"relaunch {slice_id} cause={cause} relaunches={relaunches}" + (f" (was {cleared})" if cleared else "")
    append_log(state, line, moment)
    save_state(state)
    return {
        "id": slice_id, "cause": cause, "relaunched": True, "done_already": False, "started": row["started"],
        "relaunches": relaunches, "cleared": cleared, "process_check": check, "log": line,
    }


# --------------------------------------------------------------------------
# watch (Phase 3 watchdog): one stdout line per event, for the Monitor tool
# --------------------------------------------------------------------------


def heartbeat_signature(worktree: Path, slice_id: str) -> str | None:
    """`<head sha>:<checklist mtime_ns>` ("-" for a missing part); None when neither exists.
    Kept in the watch file as the last thing seen of a slice; the age alone sets the stage."""
    if not worktree.is_dir():
        return None
    head = gs._git_out(["rev-parse", "HEAD"], worktree) or "-"
    checklist = worktree / "tasks" / "roadmap" / f"{slice_id}.md"
    mtime = str(checklist.stat().st_mtime_ns) if checklist.is_file() else "-"
    if head == "-" and mtime == "-":
        return None
    return f"{head}:{mtime}"


WATCH_REPEAT_S = 30 * 60  # a stale or dead line is said again after this long in the same stage
WATCH_STAGES = ("", "stale", "dead")  # in rising order


def watch_stage(age: int | None, stale_after: int) -> str:
    """`dead` past twice `stale_after`, `stale` past it, "" otherwise (no age: no stage)."""
    if age is None or age <= stale_after:
        return ""
    return "dead" if age > 2 * stale_after else "stale"


def watch_once(
    root: Path, slug: str | None, slices: dict[str, dict[str, Any]], use_gh: bool = False,
    now: float | None = None,
) -> list[str]:
    """One poll. `slices` maps an id to its watch record, mutated here: `stage` ("", `stale`,
    `dead`), `printed` (epoch seconds of that stage's last line) and `seen` (last
    signature). The age alone sets the stage: a rise prints the new stage at once, the same
    stage is said again every WATCH_REPEAT_S, a fall to a lower stage prints that stage, and
    a fall to none prints one `heartbeat`. While an extension runs (`extended_until`) no stage is
    printed, and the first poll after its end prints the age's stage at once. Never writes the state file, and takes no process list
    (it reads no `launcher`, `mine` or `spoken`)."""
    clock = time.time() if now is None else now
    if use_gh:
        try:
            payload = gather_status(root, slug, None, use_gh=True, now=clock, launchers=False)
        except gs.GitStateError:  # a gh timeout or crash degrades to the git-only poll
            payload = gather_status(root, slug, None, use_gh=False, now=clock, launchers=False)
    else:
        payload = gather_status(root, slug, None, use_gh=False, now=clock, launchers=False)
    stale_after = payload["stale_after"]
    events: list[str] = []
    for item in payload["slices"]:
        sid = item["id"]
        if item["status"] == "building":
            if "gone" in item["flags"]:
                events.append(f"gone id={sid}")
                continue
            record = slices.setdefault(sid, {"stage": "", "printed": 0.0, "seen": ""})
            age = item["age_min"]
            stage = watch_stage(age, stale_after)
            held = record.get("stage", "")
            shown = f"age={age if age is not None else 0}m"
            if stage == "" and held:
                events.append(f"heartbeat id={sid} {shown}")
                record.update(stage="", printed=0.0)
            elif item["extended_until"] is not None:
                record["printed"] = 0.0  # silent while it runs; the first poll after it speaks at once
            elif stage and (stage != held or clock - float(record.get("printed", 0.0)) >= WATCH_REPEAT_S):
                events.append(f"{stage} id={sid} {shown}")
                record.update(stage=stage, printed=clock)
            record["seen"] = heartbeat_signature(Path(item["worktree"]), sid) or ""
        elif sid in slices and item["status"] in ("pr-open", "merged"):
            events.append(f"done id={sid} status={item['status']}")
            del slices[sid]
    events.extend(watch_agents(payload, slices, stale_after, clock))
    return events


def watch_agents(
    payload: dict[str, Any], records: dict[str, dict[str, Any]], stale_after: int, clock: float,
) -> list[str]:
    """The agents of a poll that are not leads (planners, the integrator, the librarian, the cut agent,
    merge-forward), by the leads' rules: `stale agent <name> age=<n>m` past `stale_after`, `dead agent
    <name> age=<n>m` past twice it, each said again every WATCH_REPEAT_S, and one `heartbeat agent <name>`
    when a sign of life ends a stage; an extension silences them as it does a lead. A record is keyed `agent_watch_key(name, attempt)`: a new attempt
    starts clean, and the record of an agent that has ended or been replaced is dropped without a line."""
    live: set[str] = set()
    events: list[str] = []
    for entry in payload.get("agents", []):
        if entry["role"] == "lead" or "wait_until" in entry:  # a lead, or an agent waiting out a usage limit
            continue
        key = agent_watch_key(entry["name"], entry["attempt"])
        live.add(key)
        record = records.setdefault(key, {"stage": "", "printed": 0.0, "seen": ""})
        age = entry["age"]
        stage = watch_stage(age, stale_after)
        held = record.get("stage", "")
        shown = f"age={age if age is not None else 0}m"
        if stage == "" and held:
            events.append(f"heartbeat agent {entry['name']} {shown}")
            record.update(stage="", printed=0.0)
        elif entry.get("extended_until") is not None:
            record["printed"] = 0.0  # as for a lead
        elif stage and (stage != held or clock - float(record.get("printed", 0.0)) >= WATCH_REPEAT_S):
            events.append(f"{stage} agent {entry['name']} {shown}")
            record.update(stage=stage, printed=clock)
    for key in [k for k in records if k.startswith("agent:") and k not in live]:
        del records[key]
    return events


def watch_state_path(root: Path, slug: str) -> Path:
    """Per repository (hash of the git common dir) and per slug, under the system temp dir."""
    common = gs._git_out(["rev-parse", "--git-common-dir"], root) or root.as_posix()
    common_path = Path(common) if Path(common).is_absolute() else root / common
    key = hashlib.sha1(os.path.normcase(str(common_path.resolve())).encode("utf-8")).hexdigest()[:12]
    return Path(tempfile.gettempdir()) / f"roadmap-watch-{key}-{slug}.json"


RUNFILES_DIR = "runfiles"  # under the data folder: one hand-off folder per roadmap


def runfiles_dir(data: Path, home: Path, slug: str) -> Path:
    """A roadmap's hand-off folder, `<data>/runfiles/<key>-<slug>/`, with the watch file's key (its
    repository) and slug: kickoffs, reports and the cut's files, outside every repository. Creates nothing."""
    name = watch_state_path(home, slug).name
    return data / RUNFILES_DIR / name[len("roadmap-watch-"):-len(".json")]


def roadmap_runfiles(state: State, root: Path) -> Path:
    """This roadmap's hand-off folder: keyed by its home (the repository `root` when home is missing)."""
    home = Path(state.header["home"])
    return runfiles_dir(data_dir(), home if home.is_dir() else root, state.slug)


def runfiles_clear(data: Path, folder: Path) -> bool:
    """Remove one roadmap's hand-off folder; only a folder directly inside `<data>/runfiles/`. False when
    it is not there."""
    base = (data / RUNFILES_DIR).resolve()
    target = folder.resolve()
    if target.parent != base:
        raise RoadmapError(f"runfiles: {target.as_posix()} is not inside {base.as_posix()}; nothing removed")
    if not target.is_dir():
        return False
    shutil.rmtree(target)
    return True


REPORT_POINTER_RE = re.compile(r"^report:\s*(?P<path>\S.*?)\s*$")


def follow_report_pointer(text: str, runfiles: Callable[[], Path | None]) -> str:
    """The text `report`, `agent end --from` and the cut's report options parse. A saved reply that holds
    no closing block but a line `report: <path>`, with an absolute path to an existing file inside this
    roadmap's hand-off folder (`runfiles()`), stands for that file: its text is returned, one level only.
    Anything else is returned as it is, so the parse refuses it as it refuses a reply without a block."""
    lines = [line.strip() for line in text.splitlines()]
    headings = {heading for heading, _ in REPORT_SPECS.values()}
    if any(line in headings for line in lines):
        return text
    pointers = [match.group("path").strip("`\"'") for match in map(REPORT_POINTER_RE.match, lines) if match]
    if not pointers:
        return text
    try:
        folder = runfiles()
    except (RoadmapError, gs.GitStateError, OSError, ValueError):
        return text
    if folder is None:
        return text
    for pointer in pointers:
        path = Path(pointer)
        try:
            target = path.resolve()
            if path.is_absolute() and folder.resolve() in target.parents and target.is_file():
                return target.read_text(encoding="utf-8-sig")
        except (OSError, ValueError):
            continue
    return text


WATCH_STATE_VERSION = 2


def load_watch_state(path: Path) -> dict[str, dict[str, Any]]:
    """The watch records by slice id. A missing or unreadable file, or one in an older format
    (the `strikes` counts), loads as empty: every slice starts clean."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("version") != WATCH_STATE_VERSION:
            return {}
        slices: dict[str, dict[str, Any]] = {}
        for sid, record in dict(data.get("slices", {})).items():
            stage = str(record.get("stage", ""))
            slices[str(sid)] = {
                "stage": stage if stage in WATCH_STAGES else "",
                "printed": float(record.get("printed", 0.0)),
                "seen": str(record.get("seen", "")),
            }
        return slices
    except (OSError, AttributeError, TypeError, ValueError):
        return {}


WATCH_REPLACE_TRIES = 10  # Windows refuses the move while a reader holds the file open
WATCH_REPLACE_PAUSE_S = 0.05
_watch_replace_sleep = time.sleep  # its own name, so a test can stub it without touching the loop's sleep


def _write_watch_file(path: Path, text: str) -> None:
    """Write `text` to a temp file named for this process (two watchers never share one) and
    move it over `path` in one step, so a reader sees the old file or the new one. A move
    refused with PermissionError is tried again a few times over about half a second, then
    raised; the temp file never stays behind."""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        for attempt in range(WATCH_REPLACE_TRIES):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == WATCH_REPLACE_TRIES - 1:
                    raise
                _watch_replace_sleep(WATCH_REPLACE_PAUSE_S)
    finally:
        if tmp.exists():
            tmp.unlink()


def save_watch_state(path: Path, slices: dict[str, dict[str, Any]]) -> None:
    # atomic: a re-armed watcher never reads half a file
    _write_watch_file(path, json.dumps({"version": WATCH_STATE_VERSION, "slices": slices}))


# the watcher's lease: which process watches this roadmap, and when it last began a poll
WATCH_LEASE_VERSION = 1
WATCH_LEASE_FALLBACK_MIN = 10  # a lease whose process cannot be checked is live this long
WATCH_LEASE_PID_MAX = 2**31 - 1  # a larger pid is no process id on any platform: no lease


def watch_lease_path(root: Path, slug: str) -> Path:
    """Beside the watch file: `roadmap-watch-<key>-<slug>.lease`."""
    return watch_state_path(root, slug).with_suffix(".lease")


def write_watch_lease(path: Path, now: float, pid: int | None = None, options: dict[str, Any] | None = None) -> None:
    """`{"version": 1, "pid": <pid>, "written": <epoch seconds>}`, replaced in one step (a
    reader never sees half a lease). `options` adds the watcher's `gh` (bool), `forget` (ids),
    `launcher` (its session's `launcher_identity`, or None) and `started` (its own process's
    start, or None); without it the file is the one the released version writes."""
    data = {"version": WATCH_LEASE_VERSION, "pid": os.getpid() if pid is None else pid, "written": now, **(options or {})}
    _write_watch_file(path, json.dumps(data))


def _lease_seconds(value: Any) -> float | None:
    """Seconds since the epoch from a lease field, or None when it is no time (a bool, not a
    number, too large for a float, not finite, negative)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        stamp = float(value)
    except OverflowError:  # an integer too large for a float
        return None
    return stamp if math.isfinite(stamp) and stamp >= 0 else None


def read_watch_lease(path: Path, full: bool = False) -> dict[str, Any] | None:
    """`{"pid", "written"}`, or None when the lease is missing or cannot be parsed: no lease. A
    pid that is not a positive integer is no lease either (on POSIX, waiting on -1 would reap
    any child). `full` adds each of `gh`, `forget`, `launcher` and `started` that the file holds
    with a valid value; a lease of the released version has none, and a bad value is that key's
    absence only."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("version") != WATCH_LEASE_VERSION:
        return None
    pid, stamp = data.get("pid"), _lease_seconds(data.get("written"))
    if isinstance(pid, bool) or not isinstance(pid, int) or not 0 < pid <= WATCH_LEASE_PID_MAX:
        return None
    if stamp is None:
        return None
    lease: dict[str, Any] = {"pid": pid, "written": stamp}
    if not full:
        return lease
    if isinstance(data.get("gh"), bool):
        lease["gh"] = data["gh"]
    forget = data.get("forget")
    if isinstance(forget, list) and all(isinstance(sid, str) for sid in forget):
        lease["forget"] = forget
    launcher = data.get("launcher")
    if isinstance(launcher, str) and re.fullmatch(r"\d+@\d+", launcher):
        lease["launcher"] = launcher
    started = _lease_seconds(data.get("started"))
    if started is not None:
        lease["started"] = started
    return lease


def watch_lease_live(
    lease: dict[str, Any] | None, now: float,
    alive: Callable[[int], bool | None] | None = doctor.pid_running,
) -> bool:
    """Another watcher is live. A lease is GONE only when there is none (no file, or one that cannot
    be parsed) or when its process is not running (or cannot be checked: `alive` is None, answers
    None, or raises anything) AND it was last written more than WATCH_LEASE_FALLBACK_MIN ago: a
    watcher flickers between one monitor's expiry and the next, so a lease whose process is gone
    still counts for that long after its last poll. A lease whose process runs is live however
    old. Checking never signals or stops the process. This is the one place status, the board and
    `next` decide it."""
    if lease is None:
        return False
    if alive is not None:
        try:
            answer = alive(int(lease["pid"]))
        except Exception:  # any failure of the check is "cannot check", never an error of status
            answer = None
        if answer:
            return True
    return now - float(lease["written"]) < WATCH_LEASE_FALLBACK_MIN * 60


LEASE_GRACE_MIN = 10  # a start with no lease written since is not lost this long


def lease_grace(since: float | None, lease: dict[str, Any] | None, now: float) -> bool:
    """True while a lead or agent that started at `since` (epoch seconds) may still be waiting for its
    watcher's first lease: less than LEASE_GRACE_MIN minutes old and no lease written at or after the
    start. After that, or once a lease has been written since, the normal rules decide: no live
    lease is a loss. No known start: no grace."""
    if since is None:
        return False
    if lease is not None and float(lease["written"]) >= since:
        return False
    return now - since < LEASE_GRACE_MIN * 60


def watcher_mine(lease: dict[str, Any] | None, snapshot: ProcessSnapshot | None) -> bool | None:
    """The lease's watcher was armed by this session: True when its `launcher` is this process's
    `launcher_identity`, False when both are known and differ, None when the lease has no
    launcher, no list was read, or this process has no identity. Takes no list of its own."""
    launcher = lease.get("launcher") if lease is not None else None
    if launcher is None or snapshot is None:
        return None
    identity = launcher_identity(snapshot)
    return None if identity is None else same_identity(identity, launcher)


def watcher_facts(
    root: Path, slug: str, now: float, lease: dict[str, Any] | None = None, snapshot: ProcessSnapshot | None = None,
) -> dict[str, Any]:
    """`status --live`'s `watcher` field: `{"live", "pid", "age_min", "gh", "mine"}` of the
    watcher's lease (all None and `live` False when there is no lease; `gh` None for a lease
    of the released version; `mine` by `watcher_mine` from `snapshot`). `lease` is the lease
    already read (with `full`), when the caller has it."""
    lease = lease if lease is not None else read_watch_lease(watch_lease_path(root, slug), full=True)
    if lease is None:
        return {"live": False, "pid": None, "age_min": None, "gh": None, "mine": None}
    return {
        "live": watch_lease_live(lease, now), "pid": lease["pid"],
        "age_min": max(0, int((now - lease["written"]) // 60)),
        "gh": lease.get("gh"), "mine": watcher_mine(lease, snapshot),
    }


WATCH_DOUBLE_RETRY_S = 5  # a watcher found running is looked at again once a second this long before a refusal
_watch_double_sleep = time.sleep  # its own name, so a test can stub it without touching the loop's sleep


def _watcher_runs(lease: dict[str, Any] | None, snapshot: ProcessSnapshot | None) -> bool:
    """A process with the lease's pid and its start (`same_start`) is listed. False when there
    is no lease, the lease holds no start (the released version's), the list was not read, the
    lease is this process's own, or that pid now belongs to a process with another start."""
    if lease is None or snapshot is None or "started" not in lease or lease["pid"] == os.getpid():
        return False
    info = snapshot.processes.get(lease["pid"])
    return info is not None and info.started is not None and same_start(info.started, float(lease["started"]))


def running_watcher(
    lease: dict[str, Any] | None, snapshot: ProcessSnapshot | None, take: Callable[[], ProcessSnapshot | None],
) -> int | None:
    """The pid of another watcher of this roadmap that still runs, or None. Decided by the process,
    never by the lease's age: when the first look (`snapshot`) finds it, `take` looks again about
    once a second for WATCH_DOUBLE_RETRY_S seconds, and it counts only if every look still finds it
    (a stop followed at once by a re-arm passes; a look that cannot read the list passes)."""
    if not _watcher_runs(lease, snapshot):
        return None
    for _ in range(WATCH_DOUBLE_RETRY_S):
        _watch_double_sleep(1)
        if not _watcher_runs(lease, take()):
            return None
    return int(lease["pid"]) if lease is not None else None


def watch(
    root: Path, slug: str | None, interval: int, once: bool, reset: bool, forget: list[str], use_gh: bool,
    clock: Callable[[], float] = time.time,
) -> int:
    """Poll forever (or once), printing one flushed line per event. `reset` starts from empty
    records (run start); `forget` drops those slices' stage, print time and signature (a
    relaunch). Every turn first writes the watcher's lease (this process and `clock()`, with the
    options and the identities read once at the start), so a poll that fails or runs long still
    leaves it fresh. At its start, while another watcher of this roadmap still runs
    (`running_watcher`), it prints `error a watcher for <slug> already runs (pid <n>)` and exits 1
    without touching the lease or polling."""
    state = load_state(root, slug)
    path = watch_state_path(root, state.slug)
    lease = watch_lease_path(root, state.slug)
    # one process list per start (it costs about half a second on Windows), never one per poll
    listing = _process_snapshot(set())
    other = running_watcher(read_watch_lease(lease, full=True), listing, lambda: _process_snapshot(set()))
    if other is not None:
        print(f"error a watcher for {state.slug} already runs (pid {other})", flush=True)
        return 1
    me = listing.processes.get(os.getpid()) if listing is not None else None
    options = {
        "gh": bool(use_gh), "forget": list(forget),
        "launcher": launcher_identity(listing) if listing is not None else None,
        "started": me.started if me is not None else None,
    }
    slices = {} if reset else load_watch_state(path)
    for sid in forget:
        slices.pop(sid, None)
    while True:
        failed = False
        try:
            write_watch_lease(lease, clock(), options=options)
        except OSError as exc:  # no lease this turn; the poll still runs
            failed = True
            print(f"error lease {exc}", flush=True)
        try:
            for line in watch_once(root, slug, slices, use_gh, now=clock()):
                print(line, flush=True)
            save_watch_state(path, slices)
        except (RoadmapError, gs.GitStateError, OSError, ValueError) as exc:
            failed = True
            print(f"error {exc}", flush=True)
        if once:
            return 1 if failed else 0
        time.sleep(max(1, interval))


# --------------------------------------------------------------------------
# kickoffs and lead reports
# --------------------------------------------------------------------------

KICKOFF_KINDS = ("lead", "merge-forward", "next", "planner", "integrator", "librarian", "cut", "recheck")
KICKOFF_KEYS: tuple[str, ...] = (
    "id", "title", "size", "worktree", "branch", "trunk", "plan", "verify", "port",
    "implementers", "home", "slug", "files_owned", "gates", "out_of_scope", "env_source",
    "install", "checks", "contract_line", "git_rules", "rules_section", "repo_name",
    "gate_id", "gate_title", "done_when", "next_command", "state_file",
    "wiki_block", "wiki_script", "wiki_pages", "dep_notes", "provides",
    "context", "owned_elsewhere", "dep_provides", "wiki_rule", "blocking_gates", "codex_line",
    "spec_path", "plan_path", "handoff_ref", "wave", "integration_branch", "integration_worktree",
    "order", "slice_notes", "problem", "compile_skill", "raw_notes",
    "repo_block", "repo_line", "repo_path", "repo_trunk", "state",
    "implementer_model", "reviewer_model", "evaluator_model", "plan_check_model",
    "implementer_agent", "implementer_tools_clause", "tools_line", "owning_home", "look_at", "report_path", "early_reads",
    "recheck_files", "recheck_commits", "answers_path", "lead",
)
# the agent each kickoff starts, by kind: its report file is `<runfiles>/report-<agent name>.md`, the file of the
# user's answers for it `<runfiles>/answers-<agent name>.md`
KICKOFF_AGENT_ROLES = {
    "planner": "planner", "recheck": "planner", "cut": "cut", "merge-forward": "merge-forward", "integrator": "integrator", "librarian": "librarian",
}
# the subagents a lead or a planner starts itself, by placeholder: their model comes filled in
KICKOFF_MODEL_ROLES = {
    "implementer_model": "implementer", "reviewer_model": "reviewer", "evaluator_model": "evaluator",
    "plan_check_model": "plan-check",
}
WIKILINK_RE = re.compile(r"\[\[([a-z0-9][a-z0-9-]*)\]\]")
WIKI_PAGE_DIRS = ("entities", "concepts", "analyses", "sources")
# the closing block each subagent kind ends with: heading and keys, in order
REPORT_SPECS: dict[str, tuple[str, tuple[str, ...]]] = {
    "lead": ("## Lead report", ("slice", "pr", "status", "verification", "concerns")),
    "planner": ("## Planner report", ("slice", "spec", "plan", "size", "calls-made", "codex", "status", "concerns")),
    "integrator": ("## Integrator report", ("wave", "branch", "status", "resolved", "concerns")),
    "librarian": ("## Librarian report", ("notes", "pages", "commits", "collisions", "status")),
    "cut": ("## Cut report", ("slice", "branch", "status", "resolved", "question", "recommended", "concerns")),
}
# keys a report may carry after its required ones: absent means not reported
REPORT_OPTIONAL: dict[str, tuple[str, ...]] = {
    "lead": ("model", "wiki", "flaky"), "planner": ("model", "wiki"), "librarian": ("skipped",),
}
# the optional `wiki:` measure line: what the planner searched and cited, what the lead opened
REPORT_WIKI_RE: dict[str, re.Pattern[str]] = {
    "planner": re.compile(r"^\d+ searches, \d+ cited$"),
    "lead": re.compile(r"^\d+ cited, \d+ opened$"),
}
REPORT_WIKI_FORMAT = {"planner": "<n> searches, <n> cited", "lead": "<n> cited, <n> opened"}
SKIPPED_ITEM_RE = re.compile(r"^(?P<note>.+?)\s*\((?P<reason>.*)\)$")
REPORT_STATUSES = ("done", "blocked")
# the planner's `codex:` line: never a silent skip
CODEX_REPORT_RE = re.compile(r"^(folded \d+, rejected \d+|off|failed: .+)$")
PLANNER_WIKI_RULE = Template(
    "Repo wiki: do not read docs/wiki/index.md. Search it with `python3 \"$wiki_script\" --wiki $wiki_dir find"
    " <terms>` (`python` where `python3` is not found), at most three times, with the components and"
    " behaviours this slice touches. Open at most six pages, only ones a hit names. Cite [[page]] in the"
    " spec or the plan where a page settled a question; those citations become the lead's read list."
)
PLANNER_NO_WIKI = "No repo wiki in this repo."
# every planner, wiki or not: what the user opens after the merge lives in home
PLANNER_HOME_PATHS = (
    "A file the user must open (a runbook, an instruction) is referred to by its home path, never a worktree path."
)
# `$id` is the slice id and `$state` this script's command line (state_command), both filled by planner_vars
PLANNER_CODEX_ON = (
    "Codex review: on. Run `$state codex run $id --out "
    "<scratchpad>/codex-$id.md` through Bash with `run_in_background: true`: the review takes up to 15 minutes, "
    "longer than one Bash call may wait. Wait for its completion notice, then read the JSON it printed and "
    "`<scratchpad>/codex-$id.md`. When no completion notice has come 5 minutes past the limit, stop the "
    "background task (with `TaskStop` and its task id) and report `codex: failed: no result`. Fold in the subset "
    "it recommends once; log each rejected item with one reason under `## Codex review` in the plan. A `status` "
    "other than `completed` is reported as `codex: failed: <reason>`. A payload with `repeat: true` is this slice's "
    "earlier review, returned again: fold it in the same way and reject, with a reason, any item that no longer "
    "applies. The review is never asked for a second time."
)
PLANNER_CODEX_OFF = "Codex review: off for this slice."
# lean_agents on (settings.py): the lead starts a `tools: standard` task's implementer from the
# implementer definition, the planner marks every task. Off, all three are empty and the
# kickoffs read as they did before the setting existed.
LEAD_IMPLEMENTER_AGENT = Template(
    "A plan task may carry a `tools:` line. An implementer all of whose tasks say"
    " `tools: standard`: on its Agent call, also pass `subagent_type: \"$agent\"`, which starts it with a"
    " short tool list. An implementer with a task that says `tools: full` or has no `tools:` line: pass"
    " no `subagent_type`. An implementer started with `subagent_type` that stops because it lacks a"
    " tool: start it again with no `subagent_type`."
)
IMPLEMENTER_TOOLS_CLAUSE = "If you need a tool you do not have, stop and say which one; do not work around it."
PLANNER_TOOLS_LINE = Template(
    "Give every task of the plan one line, `tools: standard` or `tools: full (<what it needs>)`."
    " `standard` means the task needs only these tools: $tools. `full` when the task needs an MCP tool,"
    " a skill, a browser, or any tool outside that list. When unsure, `full`."
)
# an other-repo slice: the lead's paragraph on that repository's CLAUDE.md, the planner's line
# on where the code lives
LEAD_REPO_BLOCK = Template(
    "This repository's `CLAUDE.md` may lack the \"Roadmap sessions\" section. Its permanent lines bind you"
    " here: $permanent If the section is absent, add it to `$worktree/CLAUDE.md` on your branch as part of"
    " your PR (the three permanent lines, then `- Roadmap $slug: orchestrated from $owning_home.`)."
)
PLANNER_REPO_LINE = Template(
    "The slice's code lives in another repository: `$repo_path` (trunk `$repo_trunk`). Every shell command"
    ' you run starts with `cd "$repo_path" && `. `roadmap_state.py` commands are the exception: run them from'
    " `$home` exactly as written below. Grep that repository, not `$home`, for the files the slice"
    " touches; `files-owned` are paths in it; write `- repo: $repo_name` in the handoff block."
)
# appended to the planner's line when the repository's home does not exist yet: the path is
# the main checkout, maybe on another branch, so trunk files come from origin
PLANNER_NO_HOME = Template(
    " Its home is not created yet and `$repo_path` may have another branch checked out: read trunk"
    ' files with `git -C "$repo_path" show origin/$repo_trunk:<file>`, not from the checkout.'
)


def compile_skill_path() -> Path:
    """The librarian follows the roadwiki compile skill itself, read from that plugin's copy."""
    return plugin_path("roadwiki", "skills", "compile", "SKILL.md")


def agent_model_clause(role: str, state: State | None = None) -> str:
    """What a kickoff tells its reader to put on the Agent call for `role` (references/models.md): the
    roadmap's own tiers when `state` holds a `models:` choice, else the machine's."""
    alias = settings.model_for(role, roadmap_tiers(state))
    return f'pass `model: "{alias}"`' if alias else "pass no `model`"


AGENTS_DIR = Path(__file__).resolve().parents[1] / "agents"


def implementer_tools() -> list[str]:
    """The implementer definition's `tools:` list (agents/implementer.md), the one place it lives."""
    path = AGENTS_DIR / "implementer.md"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise RoadmapError(f"cannot read {path.as_posix()}: {exc}") from None
    head = text.split("---\n", 2)[1] if text.startswith("---\n") and text.count("---\n") >= 2 else ""
    for line in head.splitlines():
        if line.startswith("tools:"):
            tools = [name.strip() for name in line[len("tools:"):].split(",") if name.strip()]
            if tools:
                return tools
    raise RoadmapError(f"{path.as_posix()} has no tools: line in its frontmatter")


def lean_agent_vars() -> dict[str, str]:
    """The kickoff text lean_agents adds (settings.py); every value empty when it is off."""
    implementer = settings.agent_type("implementer")
    if implementer is None:
        return {"implementer_agent": "", "implementer_tools_clause": "", "tools_line": ""}
    return {
        "implementer_agent": " " + LEAD_IMPLEMENTER_AGENT.substitute(agent=implementer),
        "implementer_tools_clause": " " + IMPLEMENTER_TOOLS_CLAUSE,
        "tools_line": PLANNER_TOOLS_LINE.substitute(tools=", ".join(implementer_tools())),
    }


def state_command() -> str:
    """This script as a prompt names it: interpreter, path and `--data`, each quoted."""
    return f'"{Path(sys.executable).as_posix()}" "{SCRIPT_PATH.as_posix()}" --data "{data_dir().as_posix()}"'


def _template(name: str) -> Template:
    path = REFERENCES / name
    if not path.is_file():
        raise RoadmapError(f"missing template {path}")
    return Template(path.read_text(encoding="utf-8"))


TLDR_CUT = 200  # characters, as wiki_compile.py find cuts a TLDR
TLDR_RE = re.compile(r"^\s*TLDR:\s*(.*)$", re.IGNORECASE)


def page_tldr(path: Path) -> str:
    """A wiki page's first `TLDR:` line after its frontmatter, without the prefix, cut at
    TLDR_CUT characters; "" when it has none."""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    start = 0
    if lines and lines[0].strip() == "---":
        start = next((i + 1 for i, line in enumerate(lines[1:], start=1) if line.strip() == "---"), 0)
    for line in lines[start:]:
        match = TLDR_RE.match(line)
        if match:
            text = match.group(1).strip()
            return text if len(text) <= TLDR_CUT else text[:TLDR_CUT - 1].rstrip() + "…"
    return ""


def _wiki_page(wiki_root: Path, name: str) -> str | None:
    """The page's path relative to the repository, or None when no page folder holds it."""
    return next((f"{WIKI_DIR}/{d}/{name}.md" for d in WIKI_PAGE_DIRS if (wiki_root / WIKI_DIR / d / f"{name}.md").is_file()), None)


def slice_spec_rel(root: Path, row: dict[str, str]) -> str:
    """The slice's spec: the one dated like its plan (`docs/plans/<date>-<id>.md` ->
    `docs/specs/<date>-<id>-design.md`), else the newest `docs/specs/*-<id>-design.md`."""
    match = re.match(rf"^docs/plans/(\d{{4}}-\d{{2}}-\d{{2}})-{re.escape(row['id'])}\.md$", row.get("plan", ""))
    if match:
        rel = f"docs/specs/{match.group(1)}-{row['id']}-design.md"
        if (root / rel).is_file():
            return rel
    found = find_slice_doc(root, "docs/specs", row["id"], "-design")
    return found.relative_to(root).as_posix() if found else ""


def cited_pages(root: Path, rels: list[str]) -> list[str]:
    """The `[[page]]` names the files `rels` (under `root`) cite, in order of first appearance."""
    seen: list[str] = []
    for rel in rels:
        path = root / rel
        if not rel or not path.is_file():
            continue
        for name in WIKILINK_RE.findall(path.read_text(encoding="utf-8", errors="replace")):
            if name not in seen:
                seen.append(name)
    return seen


def lead_read_list(root: Path, row: dict[str, str], wiki_root: Path | None = None) -> list[str]:
    """The lead's read list: the union of the pages the slice's spec and plan cite, spec first,
    each existing page with its TLDR inline and its path; a cited page the wiki lacks is kept,
    marked. Spec and plan are read under `root` (the owning repository); pages resolve under
    `wiki_root` (an other-repo slice's wiki lives in that repository)."""
    wiki_root = wiki_root or root
    lines: list[str] = []
    for name in cited_pages(root, [slice_spec_rel(root, row), row.get("plan", "")]):
        page = _wiki_page(wiki_root, name)
        if page is None:
            lines.append(f"  - [[{name}]] (not in the wiki yet)")
        else:
            lines.append(f"  - [[{name}]] — {page_tldr(wiki_root / page) or '(no TLDR)'} (`{page}`)")
    return lines


def permanent_rules(slug: str, home: str) -> list[str]:
    """The `(permanent)` bullets of the Roadmap sessions section, each without its `- `."""
    return [line[2:] for line in _bullets(rules_render(slug, home)) if line.startswith("- (permanent)")]


def kickoff_vars(
    state: State, root: Path, slice_id: str, handoff: dict[str, Any] | None, trunk: str,
    kind: str = "lead",
) -> dict[str, str]:
    """Every template placeholder, keyed by KICKOFF_KEYS. An empty slice_id (integrator,
    librarian) leaves the slice keys blank instead of borrowing some slice's values. Only the
    lead kickoff gets the wiki block: merge-forward leads read no wiki and need no script.
    The integrator and librarian kickoffs take no slice: their keys come from the header wave
    and the repo wiki. A lead or merge-forward kickoff for an other-repo slice works in that
    repository: home, trunk and setup come from its Repos row, the plan is read by absolute
    path in the owning home. The planner of such a slice stays in the owning home."""
    home = state.header["home"]
    variables = {key: "" for key in KICKOFF_KEYS}
    variables.update({
        "trunk": trunk, "home": home, "owning_home": home, "slug": state.slug,
        "state_file": f"{STATE_DIR}/{state.slug}.md",
        "implementers": state.header["implementers-per-lead"],
        "env_source": state.header["setup-env-source"] or "(none)",
        "install": state.header["setup-install"] or "(none)",
        "checks": state.header["setup-checks"] or "(none)",
        "git_rules": (REFERENCES / "git-rules.md").as_posix(),
        "rules_section": RULES_HEADING,
        # this script's full command line: a subagent never saw the skill body that defines STATE
        "state": state_command(),
        "repo_name": _main_repo_name(Path(home)) if Path(home).is_dir() else "",
        **{key: agent_model_clause(role, state) for key, role in KICKOFF_MODEL_ROLES.items()},
        **lean_agent_vars(),
    })
    runfiles = roadmap_runfiles(state, root)  # keyed by the owning home, before an other-repo slice changes `home`

    def report_path(name: str) -> str:
        return (runfiles / f"report-{name}.md").as_posix()

    def agent_files(name: str) -> dict[str, str]:
        """The agent's report file and the file of the user's answers for it, both in the hand-off folder."""
        return {"report_path": report_path(name), "answers_path": (runfiles / f"answers-{name}.md").as_posix()}

    if kind == "integrator":
        target = integration_target(state, Path(home) if Path(home).is_dir() else root)
        variables.update(agent_files(agent_name("integrator", str(target["wave"]))))
        order = wave_order(state)
        notes = ", ".join(f"{WIKI_DIR}/raw/????-??-??-{sid}-*.md" for sid in order) or "none"
        variables.update({
            "integration_branch": target["branch"], "integration_worktree": target["worktree"],
            "wave": str(target["wave"]), "order": ", ".join(order) or "none",
            "slice_notes": notes if wiki_facts(root)["present"] else "none (no repo wiki)",
        })
    if kind == "librarian":
        wiki = wiki_facts(root)
        if not wiki["present"]:
            raise RoadmapError("no repo wiki: nothing to compile")
        skill = compile_skill_path()
        if not skill.is_file():
            raise RoadmapError(f"roadwiki compile skill not found at {skill.as_posix()}")
        script = wiki_compile_script()
        if not script:
            raise RoadmapError(
                "repo wiki present but wiki_compile.py not found: update the roadwiki plugin"
            )
        variables.update({
            "compile_skill": skill.as_posix(), "wiki_script": script, "raw_notes": str(wiki["raw_notes"]),
            "wave": state.header["wave"] or "1",
            **agent_files(agent_name("librarian", state.header["wave"] or "1")),
        })
    if not slice_id:
        return variables
    variables.update(agent_files(
        agent_name(KICKOFF_AGENT_ROLES[kind], slice_id) if kind in KICKOFF_AGENT_ROLES else f"lead-{slice_id}"
    ))
    row = slice_row(state, slice_id)
    handoff = handoff or {}
    owning_home = home
    plan = row["plan"]
    wiki_root = root
    name = slice_repo(row)
    if name:
        repo = repo_row(state, name)
        repo_home = repo["home"] or repo["path"]
        variables.update({"repo_name": name, "repo_path": repo_home, "repo_trunk": repo["trunk"]})
        if kind in ("planner", "recheck"):
            home_ok = bool(repo["home"]) and Path(repo["home"]).is_dir()
            planner_path = repo["home"] if home_ok else repo["path"]
            variables["repo_path"] = planner_path
            variables["repo_line"] = PLANNER_REPO_LINE.substitute(
                repo_path=planner_path, repo_trunk=repo["trunk"], home=owning_home, repo_name=name,
            ) + ("" if home_ok else PLANNER_NO_HOME.substitute(repo_path=planner_path, repo_trunk=repo["trunk"]))
        else:
            home = repo_home
            wiki_root = Path(home)
            plan = f"{owning_home}/{row['plan']}" if row["plan"] else ""
            variables.update({
                "home": home, "trunk": repo["trunk"],
                "install": repo["setup-install"] or "(none)",
                "checks": repo["setup-checks"] or "(none)",
                "env_source": repo["setup-env-source"] or "(none)",
                "repo_block": LEAD_REPO_BLOCK.substitute(
                    permanent=" ".join(permanent_rules(state.slug, owning_home)),
                    worktree=slice_worktree(row, Path(home), slice_git_cell(row, "branch")),
                    slug=state.slug, owning_home=owning_home,
                ),
            })
    # the planner kickoff creates no worktree and has no `$worktree`: it never meets the layout refusal
    worktree = "" if kind in ("planner", "recheck") else slice_worktree(row, Path(home), slice_git_cell(row, "branch"))
    if row["contract"] == "yes" and kind not in ("planner", "recheck"):
        variables["contract_line"] = (
            f"/contract — derive contract.md from {plan}; keep contract.md, progress.md and log.md "
            f"in {worktree}/.harness/ and first add `.harness/` to the file "
            f"`git -C \"{worktree}\" rev-parse --git-path info/exclude` names, so they never merge; where the "
            f"contract skill says to ask the human, SendMessage the orchestrator and continue on the parts "
            f"that do not depend on it; keep both tasks/roadmap/{slice_id}.md and progress.md; "
            # the contract skill uses Codex when it is available; the header's `codex: off` and the row's
            # `codex=no` cover it too
            + ("Codex is off for this slice: wherever the contract skill would use Codex, take its fallback "
               "instead and do not call Codex; " if not effective_codex(state, row) else "")
            + f"evaluators run at depth 2 (you are depth 1); on each evaluator Agent call, {variables['evaluator_model']}."
        )
    variables.update({
        "id": slice_id, "title": row["title"], "size": row["size"] or handoff.get("size", "?"),
        "lead": row["lead"] or "agent", "worktree": worktree, "branch": slice_git_cell(row, "branch"),
        "plan": plan, "verify": handoff.get("verify", "(no verify command)"),
        "port": row["port"] or "(none)",
        "files_owned": ", ".join(handoff.get("files_owned", [])) or "(none listed)",
        "gates": ", ".join(handoff.get("gates", [])) or "none",
        "out_of_scope": handoff.get("out_of_scope", "none"),
        "provides": handoff.get("provides", "none"),
    })
    if kind == "lead":
        variables["look_at"] = look_at_kickoff(
            state, slice_id, f"{state_command()} look-at-check", variables["report_path"],
        )
    if kind == "lead" and wiki_facts(wiki_root)["present"]:
        script = wiki_compile_script()
        if not script:
            raise RoadmapError(
                "repo wiki present but wiki_compile.py not found: update the roadwiki plugin"
            )
        deps = handoff.get("depends_on") or split_list(row["depends-on"])
        variables.update({
            "wiki_script": script,
            "wiki_pages": "\n".join(lead_read_list(root, row, wiki_root)) or "  (none cited)",
            "dep_notes": ", ".join(f"{WIKI_DIR}/raw/????-??-??-{dep}-*.md" for dep in deps) or "none (skip this item)",
        })
        variables["wiki_block"] = _template("lead-wiki.md").substitute(
            worktree=worktree, id=slice_id, wiki_script=script,
            wiki_pages=variables["wiki_pages"], dep_notes=variables["dep_notes"],
        ).rstrip("\n")
    return variables


def early_plan_facts(state: State, root: Path, slice_id: str) -> dict[str, Any] | None:
    """What an early planner reads: None for a slice whose wave is at most the header's (the boundary) or
    that waits on no slice. Else {trunk: home's HEAD, reads: [{slice, head, merged, worktree, notes}]},
    one entry per `plan-after` slice in order; `head` is the full id of its local branch, `notes` the raw
    notes its branch added since its `base-sha` (repo-relative). Local git reads only."""
    row = slice_row(state, slice_id)
    after = split_list(row["plan-after"])
    if int(row["wave"] or "1") <= int(state.header["wave"] or "1") or not after:
        return None
    run_root, _trunk, _ref = slice_root(state, root, slice_id)
    trunk_sha = gs._git_out(["rev-parse", "HEAD"], run_root) if run_root.is_dir() else None
    if not trunk_sha:
        raise RoadmapError(f"kickoff planner {slice_id}: the trunk's head is not readable in {run_root.as_posix()}")
    reads: list[dict[str, Any]] = []
    for dep_id in after:
        dep = slice_row(state, dep_id)
        dep_root, _t, dep_ref = slice_root(state, root, dep_id)
        branch = slice_git_cell(dep, "branch")
        dep_base = slice_git_cell(dep, "base-sha")  # a bare `git diff` argument below
        head = gs._git_out(["rev-parse", f"refs/heads/{branch}"], dep_root) if dep_root.is_dir() else None
        if not head:
            raise RoadmapError(f"kickoff planner {slice_id}: slice {dep_id} has no local branch {branch} to read")
        merged = bool(dep_ref) and branch_merged(branch, dep_base, dep_ref or "", dep_root)
        notes: list[str] = []
        if not merged and dep_base:
            listed = gs._git_out(
                ["diff", "--name-only", "--no-renames", "--diff-filter=A", dep_base, f"refs/heads/{branch}",
                 "--", f"{WIKI_DIR}/raw/"], dep_root)
            notes = [name for name in (listed or "").splitlines() if name.strip()]
        reads.append({"slice": dep_id, "head": head, "merged": merged, "worktree": dep["worktree"], "notes": notes})
    return {"trunk": trunk_sha, "reads": reads}


def early_plan_log_line(slice_id: str, facts: dict[str, Any]) -> str:
    """`early plan <id>: trunk <sha>, <slice> <sha>[, ...]`, the full heads."""
    parts = [f"trunk {facts['trunk']}", *(f"{item['slice']} {item['head']}" for item in facts["reads"])]
    return f"early plan {slice_id}: " + ", ".join(parts)


def early_plan_reads(state: State, slice_id: str) -> dict[str, Any] | None:
    """The last strict `early plan <id>:` line of the Log for this slice as {trunk, reads: {slice: sha}}, else
    None. Free text never counts: `log` refuses a text that starts `early plan `, and the pattern is anchored."""
    return early_plan_standing(state, slice_id)[0]


def early_plan_standing(state: State, slice_id: str) -> tuple[dict[str, Any] | None, str | None]:
    """(the last read line, the verdict written after it) of this slice's early plan: `({trunk, reads: {slice:
    sha}}, "stands" | "rechecked" | "blocked" | None)`, `(None, None)` without a read line. A verdict line
    before the last read line is never the verdict (a later read line reopens the re-check); both patterns are
    anchored, so free text counts for neither."""
    found: dict[str, Any] | None = None
    verdict: str | None = None
    for line in state.sections.get("Log", "").splitlines():
        match = EARLY_PLAN_LOG_RE.match(line)
        if match is not None and match.group(2) == slice_id:
            pairs = (item.split(" ") for item in match.group(4).split(", ")[1:])
            found, verdict = {"trunk": match.group(3), "reads": {name: sha for name, sha in pairs}}, None
            continue
        said = EARLY_PLAN_VERDICT_RE.match(line)
        if said is not None and said.group(2) == slice_id and found is not None:
            verdict = said.group(3)
    return found, verdict


RECHECK_BLOCKED = "re-check blocked"
RECHECK_DUE = "re-check due"  # `dispatch`'s `waiting` text for an early-planned slice with no verdict yet


def recheck_due(state: State, slice_id: str) -> bool:
    """True for a slice with an early-plan read line and no verdict after it: its re-check is due."""
    reads, verdict = early_plan_standing(state, slice_id)
    return reads is not None and verdict is None


# the git facts `recheck` reads, all from objects (never the files on disk: autocrlf changes those)
def _tree_blobs(run_root: Path, commit: str) -> dict[str, str]:
    """Every path of `commit`'s tree with its object id (`git ls-tree -r -z`); {} when git fails."""
    proc = gs._git(["ls-tree", "-r", "-z", commit], run_root)
    if proc.returncode != 0:
        return {}
    blobs: dict[str, str] = {}
    for entry in proc.stdout.split("\0"):
        meta, tab, path = entry.partition("\t")
        if tab and path:
            blobs[path] = meta.split(" ")[2]
    return blobs


def _entry_matches(path: str, entry: str) -> bool:
    """Does a tree path fall under a `files-owned` entry: the entry itself, a path below a directory entry, or
    a match of a glob entry (as the overlap matrix reads it)?"""
    bare = entry.rstrip("/")
    if path == bare or path.startswith(bare + "/"):
        return True
    return any(ch in entry for ch in "*?[") and paths_overlap(path, entry)


def recheck_facts(state: State, root: Path, slice_id: str, verdict_to_write: str | None = None) -> dict[str, Any]:
    """What `recheck <id>` finds, read-only: `{id, stands, files, commits, plan, spec, waited_on}`. `files` are the
    relied-on files the landed trunk holds in a version none of the read commits had (absent counts as a
    version); `commits` is `{trunk_read, landed, reads: {slice: head at the read}, tips: {slice: branch tip now}}`.
    Refused (RoadmapError, nothing written): no read line, a verdict already written, no plan on disk, a
    waited-on slice not on the trunk by the git rule, a waited-on slice whose `base-sha` is not a commit, an empty
    landed head, and (for the plain re-check, not a verdict) a slice whose wave is past the header's: the re-check
    runs at the slice's wave boundary. `verdict_to_write` `rechecked` lets a `blocked` verdict be replaced (the plan was made again);
    `blocked` needs no plan on disk and returns once the waited-on slices are known to be on the trunk."""
    row = slice_row(state, slice_id)
    reads, verdict = early_plan_standing(state, slice_id)
    if reads is None:
        raise RoadmapError(f"recheck {slice_id}: no early plan read line in the Log: the planner was not started early")
    if verdict is not None and not (verdict == "blocked" and verdict_to_write == "rechecked"):
        raise RoadmapError(f"recheck {slice_id}: the verdict `{verdict}` is already written after the last read line")
    slice_wave, header_wave = int(row["wave"] or "1"), int(state.header["wave"] or "1")
    if verdict_to_write is None and slice_wave > header_wave:
        raise RoadmapError(
            f"recheck {slice_id}: not yet: the slice is of wave {slice_wave} and the roadmap is in wave {header_wave}; "
            "the re-check runs at the slice's wave boundary; nothing written"
        )
    check = plan_check(state, root, slice_id)
    if not check["ok"] and verdict_to_write != "blocked":
        raise RoadmapError(f"recheck {slice_id}: no plan to re-check: " + "; ".join(check["problems"]))
    run_root, _trunk, _ref = slice_root(state, root, slice_id)
    waited = split_list(row["plan-after"])
    off_trunk: list[str] = []
    bases: dict[str, tuple[str, str]] = {}  # slice -> (base-sha, branch)
    for dep_id in waited:
        dep = slice_row(state, dep_id)
        dep_root, _t, dep_ref = slice_root(state, root, dep_id)
        branch = slice_git_cell(dep, "branch")
        dep_base = slice_git_cell(dep, "base-sha")  # a bare `git diff` argument below
        if not (dep_ref and dep_root.is_dir() and branch_merged(branch, dep_base, dep_ref, dep_root)):
            off_trunk.append(dep_id)
        bases[dep_id] = (dep_base, branch)
    if off_trunk:
        raise RoadmapError(
            f"recheck {slice_id}: not yet: {', '.join(off_trunk)} not on the trunk (merged into it); nothing written"
        )
    if verdict_to_write == "blocked":
        return {"id": slice_id, "stands": False, "files": [], "plan": "", "spec": "", "waited_on": waited, "commits": {}}
    for dep_id, (base, _branch) in bases.items():
        if not (base and gs._git_out(["rev-parse", "--verify", "-q", f"{base}^{{commit}}"], run_root)):
            raise RoadmapError(f"recheck {slice_id}: the base-sha of slice {dep_id} ({base or 'empty'}) is not a commit in {run_root.as_posix()}")
    missing = [dep_id for dep_id in waited if dep_id not in reads["reads"]]
    if missing:
        raise RoadmapError(f"recheck {slice_id}: the read line names no head for {', '.join(missing)}")
    landed = gs._git_out(["rev-parse", "HEAD"], run_root) or ""
    if not landed:
        raise RoadmapError(f"recheck {slice_id}: the trunk's head is not readable in {run_root.as_posix()}")
    read_commits = {"the trunk": reads["trunk"], **{f"slice {dep_id}": reads["reads"][dep_id] for dep_id in waited}}
    for name, sha in read_commits.items():
        if not gs._git_out(["rev-parse", "--verify", "-q", f"{sha}^{{commit}}"], run_root):
            raise RoadmapError(f"recheck {slice_id}: the commit {sha} ({name}) the planner read is not in {run_root.as_posix()}")
    tips: dict[str, str] = {}
    relied: set[str] = set()
    touched: dict[str, set[str]] = {}  # slice -> the files it changed at the head the planner read
    for dep_id, (base, branch) in bases.items():
        tip = gs._git_out(["rev-parse", f"refs/heads/{branch}"], run_root) or ""
        tips[dep_id] = tip
        for head in {reads["reads"][dep_id], tip} - {""}:
            names_changed = _git_paths(["diff", "--name-only", "--no-renames", "-z", base, head], run_root)
            relied.update(names_changed)
            if head == reads["reads"][dep_id]:
                touched[dep_id] = set(names_changed)
    trees = {name: _tree_blobs(run_root, sha) for name, sha in read_commits.items()}
    now_tree = _tree_blobs(run_root, landed)
    names = {path for tree in (*trees.values(), now_tree) for path in tree}
    for entry in check["files_owned"]:
        relied.add(entry)
        relied.update(path for path in names if _entry_matches(path, entry))
    # a slice's head is a version of a file only when that slice changed it; any other file the planner read at the trunk
    def versions(path: str) -> set[str | None]:
        owners = [dep_id for dep_id in waited if path in touched.get(dep_id, ())]
        if not owners:
            return {trees["the trunk"].get(path)}
        return {trees[f"slice {dep_id}"].get(path) for dep_id in owners}

    changed = sorted(path for path in relied if now_tree.get(path) not in versions(path))
    return {
        "id": slice_id, "stands": not changed, "files": changed, "plan": check["plan"], "spec": check["spec"],
        "waited_on": waited,
        "commits": {"trunk_read": reads["trunk"], "landed": landed,
                    "reads": {dep_id: reads["reads"][dep_id] for dep_id in waited}, "tips": tips},
    }


def recheck(
    state: State, root: Path, slice_id: str, verdict: str | None = None, now: datetime | None = None,
) -> dict[str, Any]:
    """`recheck <id>`: with no relied-on file changed, writes `early plan <id>: stands` and says so; otherwise
    returns the list and the commits and writes nothing. `verdict` (`rechecked` or `blocked`) writes that
    verdict instead, after the same refusals. Written under the lock `save_state` takes; refused writes nothing."""
    if verdict is not None and verdict not in ("rechecked", "blocked"):
        raise RoadmapError(f"recheck {slice_id}: --verdict is rechecked or blocked; `stands` is written by the plain call")
    facts = recheck_facts(state, root, slice_id, verdict)
    if verdict is None and not facts["stands"]:
        return facts
    word = verdict or "stands"
    line = f"early plan {slice_id}: {word}"
    append_log(state, line, now)
    save_state(state)
    return {**facts, "verdict": word, "log": line}


def early_reads_text(state: State, facts: dict[str, Any] | None) -> str:
    """The planner kickoff's extra lines, each under `integrate` for a waited-on slice not yet on the trunk; the
    empty string (nothing is added to the kickoff) at the boundary, under another policy, or when all are merged."""
    if facts is None or state.header["merge-policy"] != "integrate":
        return ""
    lines = []
    for item in facts["reads"]:
        if item["merged"]:
            continue
        where = Path(item["worktree"]).as_posix() if item["worktree"] else ""
        notes = ", ".join(f"{where}/{name}" if where else name for name in item["notes"]) or "none"
        lines.append(
            f"   Slice `{item['slice']}` is built but not on the trunk: its code is read under"
            f" `{where or 'its branch ' + item['slice']}` (read only, never write there). Its raw notes: {notes}."
        )
    return "".join(f"\n{line}" for line in lines)


def planner_vars(state: State, root: Path, slice_id: str, today: date) -> dict[str, str]:
    """The planner kickoff's inputs: the slice's Context, what other planned slices own, what
    its dependencies provide, its blocking gates, the wiki rule, Codex, and where to write."""
    row = slice_row(state, slice_id)
    handoffs = load_handoffs(state, root)
    owned = [
        f"{sid}: {', '.join(block['files_owned']) or '(none listed)'}"
        for sid, block in handoffs.items() if sid != slice_id
    ]
    provides = [
        f"{dep}: {handoffs[dep]['provides']}" if dep in handoffs else f"{dep}: (not planned yet)"
        for dep in split_list(row["depends-on"])
    ]
    blocking = [
        f"{g['id']} — {g['done-when']}" for g in state.gates
        if g["ticked"] != "yes" and g["kind"] != "advisory" and slice_id in gate_blocks(g)
    ]
    day = today.isoformat()
    script = ""
    if wiki_facts(root)["present"]:
        script = wiki_compile_script()
        if not script:
            raise RoadmapError(
                "repo wiki present but wiki_compile.py not found: update the roadwiki plugin"
            )
        home = state.header["home"] if Path(state.header["home"]).is_dir() else root.as_posix()
        rule = PLANNER_WIKI_RULE.substitute(wiki_script=script, wiki_dir=f"{Path(home).as_posix()}/{WIKI_DIR}")
    else:
        rule = PLANNER_NO_WIKI
    return {
        "context": state.context.get(slice_id) or "(no Context block)",
        "owned_elsewhere": "; ".join(owned) or "none",
        "dep_provides": "; ".join(provides) or "none",
        "wiki_rule": f"{rule} {PLANNER_HOME_PATHS}",
        "wiki_script": script,
        "early_reads": early_reads_text(state, early_plan_facts(state, root, slice_id)),
        "blocking_gates": "; ".join(blocking) or "none",
        "codex_line": (PLANNER_CODEX_ON.replace("$state", state_command()).replace("$id", slice_id)
                       if effective_codex(state, row) else PLANNER_CODEX_OFF),
        "spec_path": f"docs/specs/{day}-{slice_id}-design.md",
        "plan_path": f"docs/plans/{day}-{slice_id}.md",
        "handoff_ref": (REFERENCES / "handoff-block.md").as_posix(),
    }


def recheck_vars(facts: dict[str, Any]) -> dict[str, str]:
    """The re-check kickoff's inputs from `recheck_facts`: the two files it names, the changed relied-on files
    and the commits to compare (what the planner read, the branch tips now, the landed trunk)."""
    commits = facts["commits"]
    lines = [f"   The trunk when the planner read: `{commits['trunk_read']}`."]
    for dep_id in facts["waited_on"]:
        tip = commits["tips"].get(dep_id, "")
        now = f"; its branch now: `{tip}`" if tip and tip != commits["reads"][dep_id] else ""
        lines.append(f"   Slice `{dep_id}` when the planner read: `{commits['reads'][dep_id]}`{now}.")
    lines.append(f"   The landed trunk (the checkout you work in): `{commits['landed']}`.")
    return {
        "spec_path": facts["spec"], "plan_path": facts["plan"], "handoff_ref": (REFERENCES / "handoff-block.md").as_posix(),
        "recheck_files": ", ".join(f"`{path}`" for path in facts["files"]),
        "recheck_commits": "\n".join(lines),
    }


KICKOFF_PROMPT = "Read {path} and follow it: it is your whole instruction."


def _runfiles_of(cwd: Path, slug: str | None) -> Path | None:
    """The hand-off folder of the roadmap open at `cwd`, for a command that needs no state file."""
    root = _root(cwd)
    return roadmap_runfiles(load_state(root, slug), root)


def _report_folder(variables: dict[str, str]) -> None:
    """The agent writes its report into the hand-off folder at once: rendering its kickoff creates it. A render
    is a launch, so the report an earlier agent of that name left (parsed when it arrived) is removed: the new
    agent's Write never meets an unread file, and a reply naming the path without a fresh write finds none.
    Only that one file, only inside a runfiles folder; a file that cannot be removed (a lock) is left. The agent's
    answers file stays: an answer outlives a relaunch, and the close removes the folder (`runfiles_clear`)."""
    if not variables["report_path"]:
        return
    report = Path(variables["report_path"])
    report.parent.mkdir(parents=True, exist_ok=True)
    if report.parent.parent.name == RUNFILES_DIR and report.is_file():
        try:
            report.unlink()
        except OSError:
            pass


def render_kickoff(
    kind: str, state: State, root: Path, ident: str | None,
    handoffs: dict[str, dict[str, Any]], trunk: str, next_cmd: str,
    today: date | None = None, problem: str = "", payload: dict[str, Any] | None = None,
) -> str:
    """One kickoff's text. `next` reads `payload` (a `status` payload; `next_command` alone
    when omitted) for the hand-off block."""
    if kind not in KICKOFF_KINDS:
        raise RoadmapError(f"kickoff kind {kind!r} not in {KICKOFF_KINDS}")
    if kind in ("integrator", "librarian"):  # no slice id: the header wave and the repo wiki
        if kind == "integrator" and not problem.strip():
            raise RoadmapError("kickoff integrator needs --problem-from <file>")
        variables = kickoff_vars(state, root, "", None, trunk, kind)
        _report_folder(variables)
        variables["problem"] = problem.strip()
        return _template(f"{kind}-kickoff.md").substitute(variables).rstrip("\n")
    if kind == "next":
        return next_block(state, root, payload or {"next_command": next_cmd})
    if not ident:
        raise RoadmapError(f"kickoff {kind} needs a slice id")
    row = slice_row(state, ident)
    if kind == "lead" and not row["plan"]:
        raise RoadmapError(f"slice {ident} has no plan; /roadmap:plan {ident} comes first")
    if kind == "planner":
        if row["lane"] == "parked":
            raise RoadmapError(f"slice {ident} is parked; a parked slice gets no planner")
        if row["plan"]:
            raise RoadmapError(f"slice {ident} already has a plan")
    if kind == "cut" and not problem.strip():
        raise RoadmapError("kickoff cut needs --problem-from <file>")
    facts: dict[str, Any] = {}
    if kind == "recheck":  # refused before anything is made: no re-check due, or nothing changed
        facts = recheck_facts(state, root, ident)
        if facts["stands"]:
            raise RoadmapError(
                f"kickoff recheck {ident}: no relied-on file changed: run `recheck {ident}`, it writes `stands`"
            )
    variables = kickoff_vars(state, root, ident, handoffs.get(ident), trunk, kind)
    _report_folder(variables)
    variables["problem"] = problem.strip() if kind == "cut" else problem
    if kind == "recheck":
        variables.update(recheck_vars(facts))
        return _tidy(_template("recheck-kickoff.md").substitute(variables))
    if kind == "planner":
        variables.update(planner_vars(state, root, ident, today or date.today()))
        return _tidy(_template("plan-kickoff.md").substitute(variables))
    name = {"lead": "lead-kickoff.md", "cut": "cut-kickoff.md"}.get(kind, "merge-forward-kickoff.md")
    # an empty $contract_line leaves a blank first line; strip it
    return _tidy(_template(name).substitute(variables)).lstrip("\n")


NEXT_HEADER = "Next, in a clean session: /clear here, or a new session in {where}"
# /roadmap:done from the main checkout: the session in home cannot be the one cleared
NEXT_HEADER_NEW = "Next, in a new session in {where}"
# a running roadmap with nothing open: done finishes the tail first, tune would refuse
DONE_FINISH = "/roadmap:done   (finishes the run's last steps and stops at merged with the closing message)"


def _done_from(state: State, root: Path, payload: dict[str, Any]) -> str:
    """Where /roadmap:done is typed: the main checkout when intake made home (the close removes
    home and refuses to run inside it), home otherwise."""
    home = Path(state.header["home"]).as_posix()
    if state.header.get("home-created") == "yes":
        return payload.get("main_checkout") or main_checkout(Path(home) if Path(home).is_dir() else root).as_posix()
    return home


# --------------------------------------------------------------------------
# the closing messages: what `kickoff next` prints at merged (1 or 2) and released (3)
# --------------------------------------------------------------------------
# Each line shape is a constant, so a test and the texts pin the same words. A slot without data drops its line
# (or its clause); no placeholder text is ever printed.

# `close facts --from <file>`: the tail's facts, one Log line per call holding a JSON object; the last such line
# wins as a whole, so a tune round's tail replaces every fact of the round before. `log` refuses the prefix.
CLOSE_FACTS_LOG = "close facts: "
CLOSE_FACTS_LOG_RE = re.compile(LOG_STAMP + r"close facts: (\{.*\})$")
CLOSE_FACTS_KEYS: tuple[str, ...] = ("tests", "review", "reason")
CLOSE_REVIEW_MAX = 5
# the orchestrator's `log` line for a worktree the close or the tail kept: `kept worktree <path>: <reason>`
KEPT_WORKTREE_LOG_RE = re.compile(LOG_STAMP + r"kept worktree (.+?)(?:: .*)?$")

MESSAGE_RESULT = "**Result**"
MESSAGE_SLICES = "- **Slices:** {merged} of {total} merged{repos}{parked}"
MESSAGE_SLICES_REPOS = ", in {repos}"
MESSAGE_SLICES_REPO = "`{name}` ({merged})"
MESSAGE_SLICES_PARKED = ", {parked} parked"
MESSAGE_TESTS = "- **Tests:** {tests}"
MESSAGE_LEFT_OVER = '- **Left over:** {what}, none blocking. Details: `TODOS.md`, under "{section}"'
MESSAGE_LEFT_OVER_FOLDERS = "- **Left over:** {what}, none blocking. `/roadmap:done` names them."
MESSAGE_DASHBOARD = "- **Dashboard:** {url}"
MESSAGE_OPEN = "Open a clean Claude session in `{folder}` and paste this:"
# the guided session's prompt (message 1, and the other statuses' block); the messages put it in backticks
MESSAGE_PASTE_YOU = 'Read {you} and guide me through the tasks under "Do now", one at a time.'
MESSAGE_TRUNK = "the trunk `{trunk}`"
MESSAGE_MAIN = "`{main}`"

# the clause of message 1's first line that names the hold; the board's Close card prints it alone
MESSAGE_1_HOLD = "{tasks} before you can review it."
MESSAGE_1_HEAD = "**{name} is built and merged into {where}, and every check passes. " + MESSAGE_1_HOLD + "**"
MESSAGE_1_TASKS = ("1 manual task needs you", "{n} manual tasks need you")
MESSAGE_1_NEXT = "**Next: do these with Claude**"
MESSAGE_1_BOARD = "Each card on the dashboard turns done as its task is ticked: {url}"
MESSAGE_1_THEN = "When all are done, Claude tells you {slug} is ready to review."

MESSAGE_2_HEAD = ("**{name} is ready for your review. It is merged into the trunk `{trunk}` and every check passes."
                  " Nothing is live yet.**")
MESSAGE_2_HEAD_MAIN = "**{name} is ready for your review. It is merged into `{main}` and every check passes.**"
MESSAGE_2_STEP_1 = "**Step 1: review the preview**"
MESSAGE_2_STEP_1_RESULT = "**Step 1: review the result** on {where}"
MESSAGE_2_STEP_2 = "**Step 2: choose**, in a clean session in `{folder}`"
MESSAGE_2_STEP_2_EACH = "**Step 2: choose**, each in a clean session in the folder it names"
MESSAGE_2_DONE = "- **It looks right:** {folder}type `/roadmap:done`. {what}"
MESSAGE_2_TUNE = ("- **It needs changes:** {folder}type `/roadmap:tune` for one more round of fixes."
                  " You then come back to this message.")
MESSAGE_2_IN = "in `{folder}`, "
MESSAGE_2_CLOSES = "It closes the roadmap; the work is already on main."
MESSAGE_2_RELEASES_ONE = "It asks once, then releases the trunk `{trunk}` to `{main}` (this may deploy your live site)."
MESSAGE_2_RELEASES_TWO = "It asks once, then releases both repositories to main (this may deploy your live site)."
MESSAGE_2_RELEASES_MANY = "It asks once, then releases the {n} repositories to main (this may deploy your live site)."
MESSAGE_2_RECOMMENDED = "Recommended: `/roadmap:done` if the {what} looks right{because}."
MESSAGE_2_BECAUSE = ", because {reason}"

MESSAGE_3_HEAD_NONE = "**{name} is closed. It was built on `{main}`, so there was no release.**"
MESSAGE_3_HEAD_ONE = "**{name} is released to `{main}`, and the roadmap is closed.**"
MESSAGE_3_HEAD_TWO = "**{name} is released to main in both repositories, and the roadmap is closed.**"
MESSAGE_3_HEAD_MANY = "**{name} is released to main in the {n} repositories, and the roadmap is closed.**"
MESSAGE_3_TASKS = "**Follow-up tasks**"
MESSAGE_3_REMAIN = ("1 task remains", "{n} tasks remain")
MESSAGE_3_REMAIN_LIVE = "{remain} now that the release is live. {already}"
MESSAGE_3_REMAIN_NO_RELEASE = "{remain}. {already}"
MESSAGE_3_ALREADY = ('It is already in `TODOS.md`, under "{section}".', 'They are already in `TODOS.md`, under "{section}".')
MESSAGE_3_TASK = "{n}. {title}"
MESSAGE_3_TASK_WHEN = "{n}. {title}: {when}"
MESSAGE_3_WHEN = "**When you want to do them**"
MESSAGE_3_PASTE = ('Read {folder}/TODOS.md and guide me through the tasks under "{section}", one at a time.'
                   " Tick each one when it is done.")
MESSAGE_3_DASHBOARD = ("**Dashboard:** {url} shows the finished roadmap. Use **Save a copy** there to keep it;"
                       " it shuts down after you close the tab.")

# the other statuses' block, after the paste line(s): the count of the task file's "Do now" tasks, and its prompt
NEXT_YOU_FIRST = ("1 manual task needs you first", "{n} manual tasks need you first")
NEXT_YOU_FIRST_LINE = "{tasks}. In a clean Claude session in `{home}`, paste:"


def _count_words(n: int, shapes: tuple[str, str]) -> str:
    """`shapes[0]` for one, `shapes[1]` with `{n}` for any other number."""
    return shapes[0] if n == 1 else shapes[1].format(n=n)


def _and_list(items: list[str]) -> str:
    """`a`, `a and b`, `a, b and c`."""
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def parse_close_facts(text: str) -> dict[str, Any]:
    """A `close facts --from` file: lines `tests: <text>` (one at most), `review: <text>` (CLOSE_REVIEW_MAX at most)
    and `reason: <text>` (one at most), in any order, blank lines skipped. Any other line, a second `tests` or
    `reason`, a review line past the limit or an empty text refuses the whole file, the line named; each text takes
    a free value's check (`check_free_value`). A reason is kept without a leading "because" and one final period."""
    facts: dict[str, Any] = {"tests": "", "review": [], "reason": ""}
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        key, sep, value = line.strip().partition(":")
        where = f"close facts --from line {number}"
        if not sep or key not in CLOSE_FACTS_KEYS:
            raise RoadmapError(f"{where} is not `tests: <text>`, `review: <text>` or `reason: <text>`: {line!r}")
        value = value.strip()
        if key == "reason":
            value = re.sub(r"^because\b\s*", "", value, flags=re.IGNORECASE)
            value = value[:-1].rstrip() if value.endswith(".") else value
        if not value:
            raise RoadmapError(f"{where} has an empty text: {line!r}")
        value = check_free_value(value, where)
        if key == "review":
            if len(facts["review"]) == CLOSE_REVIEW_MAX:
                raise RoadmapError(f"{where}: a review line past the {CLOSE_REVIEW_MAX} a message shows: {line!r}")
            facts["review"].append(value)
        elif facts[key]:
            raise RoadmapError(f"{where}: a second `{key}` line; give one: {line!r}")
        else:
            facts[key] = value
    return facts


def close_facts_record(state: State, facts: dict[str, Any]) -> dict[str, Any]:
    """Write one set of facts (`parse_close_facts`) as one Log line; it replaces every set before it."""
    append_log(state, CLOSE_FACTS_LOG + json.dumps(facts, ensure_ascii=False))
    return facts


def close_facts(state: State) -> dict[str, Any]:
    """The last set `close facts` wrote, else empty values: `{tests, review, reason}`. A line whose object does not
    parse, or holds another shape, is ignored."""
    found: dict[str, Any] = {"tests": "", "review": [], "reason": ""}
    for line in state.sections.get("Log", "").splitlines():
        match = CLOSE_FACTS_LOG_RE.match(line)
        if not match:
            continue
        try:
            data = json.loads(match.group(2))
        except ValueError:
            continue
        if (isinstance(data, dict) and set(data) == set(CLOSE_FACTS_KEYS) and isinstance(data["tests"], str)
                and isinstance(data["reason"], str) and isinstance(data["review"], list)
                and all(isinstance(item, str) for item in data["review"])):
            found = {"tests": data["tests"], "review": data["review"][:CLOSE_REVIEW_MAX], "reason": data["reason"]}
    return found


def later_open_items(state: State, root: Path) -> int:
    """The unticked items of home's `TODOS.md` under `## Roadmap <slug>: later`, read now: the `- [ ]` lines at the
    section's top indent, marked or not. No file or no section: 0."""
    path = _you_base(state, root) / "TODOS.md"
    try:
        lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    except OSError:
        return 0
    heading = todo_heading(state.slug, "later")
    start = next((i for i, line in enumerate(lines) if line.strip() == heading), None)
    if start is None:
        return 0
    end = next((j for j in range(start + 1, len(lines)) if TODO_SECTION_END_RE.match(lines[j])), len(lines))
    items = [(_todo_indent(line), bool(TODO_OPEN_RE.match(line))) for line in lines[start + 1:end] if TODO_RE.match(line)]
    if not items:
        return 0
    top = min(indent for indent, _ in items)
    return sum(1 for indent, unticked in items if indent == top and unticked)


def kept_folders(state: State) -> list[str]:
    """The paths of the Log's `kept worktree <path>: <reason>` lines whose folder still exists, each once."""
    paths: list[str] = []
    for line in state.sections.get("Log", "").splitlines():
        match = KEPT_WORKTREE_LOG_RE.match(line)
        if match and match.group(2) not in paths and Path(match.group(2)).is_dir():
            paths.append(match.group(2))
    return paths


def _answering_board(state: State) -> str:
    """The recorded board's address when it answers (`board_alive`, as `next` checks it), else "": never started.
    At `released` with no board in the header (`board freeze` cleared it), the board of the Log's last
    `board frozen <url>` line, while it answers as frozen (`board_frozen_alive`)."""
    url = board_header(state)[0]
    if not url and state.header["status"] == "released":
        url = board_frozen_url(state)
        return url if url and board_frozen_alive(url, state.slug) else ""
    return url if url and board_alive(url, state.slug) else ""


def _close_trunks(root: Path, payload: dict[str, Any]) -> tuple[str, str]:
    """(trunk, main) of this repository: the status payload's, else read from git."""
    if payload.get("trunk") and payload.get("main_branch"):
        return payload["trunk"], payload["main_branch"]
    return _you_trunks(root)


def release_repos(state: State, root: Path, payload: dict[str, Any]) -> list[dict[str, str]]:
    """The repositories `/roadmap:done` releases, `{name, trunk, main}`: each whose trunk is not its main. This one
    first (`_close_trunks`), then each Repos row that received a merge in this roadmap (a slice of its lane is
    `merged` in the payload, as `/roadmap:done` §3 asks; a row whose slices were all parked releases nothing): its
    `trunk` cell, and its main read from its home, else its main checkout, else `main` (the state file stores no main
    of another repository). An empty trunk cell is no release."""
    out: list[dict[str, str]] = []
    trunk, main = _close_trunks(root, payload)
    if trunk != main:
        out.append({"name": _main_repo_name(_you_base(state, root)), "trunk": trunk, "main": main})
    merged_in = {item.get("repo") for item in payload.get("slices") or [] if item.get("status") == "merged"}
    for repo in state.repos:
        if repo["name"] not in merged_in:
            continue
        where = next((Path(p) for p in (repo["home"], repo["path"]) if p and Path(p).is_dir()), None)
        try:
            other_main = (gs.detect_main_branch(where) if where is not None else "") or "main"
        except (gs.GitStateError, OSError):
            other_main = "main"
        if repo["trunk"] and repo["trunk"] != other_main:
            out.append({"name": repo["name"], "trunk": repo["trunk"], "main": other_main})
    return out


def _result_lines(state: State, root: Path, payload: dict[str, Any]) -> list[str]:
    """The Slices and Tests lines of the Result part, each only with data. Slices: `merged_count`, then the merged
    count per repository when more than one has merged slices (this one first, named by its main checkout's folder),
    then the parked ones."""
    lines: list[str] = []
    slices = payload.get("slices") or []
    merged, total = merged_count(slices)
    if total:
        own = _main_repo_name(_you_base(state, root))
        per_repo: dict[str, int] = {}
        for item in sorted(slices, key=lambda s: bool(s.get("repo"))):
            if item["status"] == "merged":
                name = item.get("repo") or own
                per_repo[name] = per_repo.get(name, 0) + 1
        repos = MESSAGE_SLICES_REPOS.format(repos=_and_list(
            [MESSAGE_SLICES_REPO.format(name=name, merged=n) for name, n in per_repo.items()]
        )) if len(per_repo) > 1 else ""
        parked = sum(1 for item in slices if item["status"] == "parked")
        lines.append(MESSAGE_SLICES.format(
            merged=merged, total=total, repos=repos, parked=MESSAGE_SLICES_PARKED.format(parked=parked) if parked else "",
        ))
    tests = close_facts(state)["tests"]
    if tests:
        lines.append(MESSAGE_TESTS.format(tests=tests))
    return lines


def _left_over_line(state: State, root: Path) -> str:
    items, folders = later_open_items(state, root), len(kept_folders(state))
    item_words = _count_words(items, ("1 item", "{n} items"))
    folder_words = _count_words(folders, ("1 folder", "{n} folders"))
    section = todo_heading(state.slug, "later")[3:]
    if items and folders:
        return MESSAGE_LEFT_OVER.format(what=f"{item_words} and {folder_words}", section=section)
    if items:
        return MESSAGE_LEFT_OVER.format(what=item_words, section=section)
    if folders:
        return MESSAGE_LEFT_OVER_FOLDERS.format(what=folder_words)
    return ""


def _parts(*parts: list[str]) -> str:
    """The message's parts, each a list of lines, a blank line between two; an empty part is left out."""
    return "\n\n".join("\n".join(part) for part in parts if part)


def _close_you(state: State, root: Path, payload: dict[str, Any]) -> str:
    home = Path(state.header["home"])
    return payload.get("you_path") or you_path(home if home.is_dir() else root, state.slug).resolve().as_posix()


def close_message_one(state: State, root: Path, payload: dict[str, Any], holds: list[str]) -> str:
    """Message 1: merged, and a task holds the close (`close_holds`). The task file's prompt, never a list."""
    trunk, main = _close_trunks(root, payload)
    home = Path(state.header["home"]).as_posix()
    where = MESSAGE_TRUNK.format(trunk=trunk) if trunk != main else MESSAGE_MAIN.format(main=main)
    head = MESSAGE_1_HEAD.format(
        name=state.slug[:1].upper() + state.slug[1:], where=where, tasks=_count_words(len(holds), MESSAGE_1_TASKS),
    )
    result = [line for line in [*_result_lines(state, root, payload), _left_over_line(state, root)] if line]
    board = _answering_board(state)
    return _parts(
        [head],
        [MESSAGE_RESULT, *result] if result else [],
        [MESSAGE_1_NEXT, MESSAGE_OPEN.format(folder=home)],
        [f"`{MESSAGE_PASTE_YOU.format(you=_close_you(state, root, payload))}`"],
        [*([MESSAGE_1_BOARD.format(url=board)] if board else []), MESSAGE_1_THEN.format(slug=state.slug)],
    )


def message_one_hold(count: int) -> str:
    """Message 1's clause on the hold alone: `2 manual tasks need you before you can review it.`"""
    return MESSAGE_1_HOLD.format(tasks=_count_words(count, MESSAGE_1_TASKS))


def message_two_step_one(state: State, root: Path, payload: dict[str, Any]) -> str:
    """Message 2's Step 1 head line: the preview's when the header has one, else the result's on the trunk (or main)."""
    if state.header["preview-url"]:
        return MESSAGE_2_STEP_1
    trunk, main = _close_trunks(root, payload)
    return MESSAGE_2_STEP_1_RESULT.format(
        where=MESSAGE_TRUNK.format(trunk=trunk) if trunk != main else MESSAGE_MAIN.format(main=main))


def message_two_choices(state: State, root: Path, payload: dict[str, Any]) -> list[str]:
    """Message 2's Step 2: where to type, then done (what it releases) and tune, each with its folder when the two
    differ. Local git only (`release_repos`, `_done_from`), never the board: the board's Close card prints it too."""
    releases = release_repos(state, root, payload)
    if not releases:
        what = MESSAGE_2_CLOSES
    elif len(releases) == 1:
        what = MESSAGE_2_RELEASES_ONE.format(trunk=releases[0]["trunk"], main=releases[0]["main"])
    elif len(releases) == 2:
        what = MESSAGE_2_RELEASES_TWO
    else:
        what = MESSAGE_2_RELEASES_MANY.format(n=len(releases))
    home, done_from = Path(state.header["home"]).as_posix(), _done_from(state, root, payload)
    if done_from == home:
        return [MESSAGE_2_STEP_2.format(folder=home), MESSAGE_2_DONE.format(folder="", what=what),
                MESSAGE_2_TUNE.format(folder="")]
    return [MESSAGE_2_STEP_2_EACH, MESSAGE_2_DONE.format(folder=MESSAGE_2_IN.format(folder=done_from), what=what),
            MESSAGE_2_TUNE.format(folder=MESSAGE_2_IN.format(folder=home))]


def close_message_two(state: State, root: Path, payload: dict[str, Any]) -> str:
    """Message 2: merged, nothing holds the close. The review (the preview, the open `release` checks, the tail's
    review points), then tune or done, then the recommendation."""
    trunk, main = _close_trunks(root, payload)
    name = state.slug[:1].upper() + state.slug[1:]
    head = (MESSAGE_2_HEAD.format(name=name, trunk=trunk) if trunk != main
            else MESSAGE_2_HEAD_MAIN.format(name=name, main=main))
    facts = close_facts(state)
    board = _answering_board(state)
    result = [*_result_lines(state, root, payload), *([MESSAGE_DASHBOARD.format(url=board)] if board else [])]
    preview = state.header["preview-url"]
    step_1 = [message_two_step_one(state, root, payload), *([preview] if preview else [])]
    step_1 += [
        f"- {g['title']}: {g['done-when'].strip()}" if g["done-when"].strip() else f"- {g['title']}"
        for g in state.gates if g["kind"] == "release" and g["ticked"] != "yes"
    ]
    step_1 += [f"- {point}" for point in facts["review"]]
    step_2 = message_two_choices(state, root, payload)
    because = MESSAGE_2_BECAUSE.format(reason=facts["reason"]) if facts["reason"] else ""
    return _parts(
        [head],
        [MESSAGE_RESULT, *result] if result else [],
        step_1,
        step_2,
        [MESSAGE_2_RECOMMENDED.format(what="preview" if preview else "result", because=because)],
    )


def _close_folder(state: State, root: Path) -> str:
    """Where the session after the close opens: home, or the main checkout when intake made home (the close
    removes it) or home is gone."""
    home = Path(state.header["home"])
    if state.header.get("home-created") == "yes" or not home.is_dir():
        return main_checkout(home if home.is_dir() else root).as_posix()
    return home.as_posix()


def close_message_three(state: State, root: Path, payload: dict[str, Any]) -> str:
    """Message 3: released. The release (or that there was none), then the open after-release tasks, already in
    `TODOS.md`, and the prompt that works through them; the board's line when it answers."""
    name = state.slug[:1].upper() + state.slug[1:]
    releases = release_repos(state, root, payload)
    if not releases:
        head = MESSAGE_3_HEAD_NONE.format(name=name, main=_close_trunks(root, payload)[1])
    elif len(releases) == 1:
        head = MESSAGE_3_HEAD_ONE.format(name=name, main=releases[0]["main"])
    elif len(releases) == 2:
        head = MESSAGE_3_HEAD_TWO.format(name=name)
    else:
        head = MESSAGE_3_HEAD_MANY.format(name=name, n=len(releases))
    tasks = [g for g in state.gates if g["kind"] == "advisory" and g["ticked"] != "yes"
             and parse_ready_when(g["ready-when"])[0] == "released"]
    section = todo_heading(state.slug, "follow-up")[3:]
    board = _answering_board(state)
    dashboard = [MESSAGE_3_DASHBOARD.format(url=board)] if board else []
    if not tasks:
        return _parts([head], dashboard)
    remain = _count_words(len(tasks), MESSAGE_3_REMAIN)
    listed: list[str] = []
    for number, gate in enumerate(tasks, start=1):
        when = next((step[len("When:"):].strip() for step in _you_steps(gate, state) if step.startswith("When:")), "")
        when = when[:-1].rstrip() if when.endswith(".") else when
        listed.append(MESSAGE_3_TASK_WHEN.format(n=number, title=gate["title"], when=when) if when
                      else MESSAGE_3_TASK.format(n=number, title=gate["title"]))
    folder = _close_folder(state, root)
    return _parts(
        [head],
        [MESSAGE_3_TASKS, (MESSAGE_3_REMAIN_LIVE if releases else MESSAGE_3_REMAIN_NO_RELEASE).format(
            remain=remain, already=MESSAGE_3_ALREADY[len(tasks) > 1].format(section=section)), *listed],
        [MESSAGE_3_WHEN, MESSAGE_OPEN.format(folder=folder)],
        [f"`{MESSAGE_3_PASTE.format(folder=folder, section=section)}`"],
        dashboard,
    )


def _close_hold_ids(state: State, root: Path, payload: dict[str, Any]) -> list[str]:
    """The payload's `close_holds`; a payload without it (an old call shape) reads them from the slices it has,
    else from local refs (`local_merged_ids`)."""
    if "close_holds" in payload:
        return list(payload["close_holds"])
    slices = payload.get("slices")
    merged = ({item["id"] for item in slices if item["status"] == "merged"} if slices is not None
              else local_merged_ids(state, root))
    return [g["id"] for g in close_holds(state, merged)]


def next_message(state: State, root: Path, payload: dict[str, Any]) -> int:
    """Which message `kickoff next` prints: 1 at merged while a task holds the close, 2 at merged otherwise, 3 at
    released (also while the close is not finished), 0 (the `Next, in a clean session` block) at any other status."""
    status = state.header["status"]
    if status == "released":
        return 3
    if status == "merged":
        return 1 if _close_hold_ids(state, root, payload) else 2
    return 0


def next_paste_lines(state: State, root: Path, payload: dict[str, Any]) -> list[str]:
    """The line(s) to paste after the clear, by status: intake -> `/roadmap:setup <slug>` once
    every slice is settled (else `/roadmap:intake`); setup to running and tuning ->
    `/roadmap:run`, with `tick <ids>` for the ready slice gates while running; a running
    roadmap with nothing open -> `/roadmap:done`, which finishes the tail and stops at merged;
    an unknown status (`next_command` none) -> `/roadmap:intake` for new work. Merged and
    released print a closing message instead (`next_message`)."""
    status = state.header["status"]
    command = payload.get("next_command") or next_command(state, {})
    if command == "none":
        return ["/roadmap:intake   (new work)"]
    if status == "intake":
        return [f"/roadmap:setup {state.slug}" if command == "/roadmap:setup" else "/roadmap:intake"]
    if command == "/roadmap:done":
        return [DONE_FINISH]
    by_id = {g["id"]: g for g in state.gates}
    ticks = [
        gid for gid in payload.get("gates_ready", [])
        if gid in by_id and by_id[gid]["kind"] == "slice" and by_id[gid]["ticked"] != "yes"
    ]
    return ["/roadmap:run" + (f" tick {' '.join(ticks)}" if ticks and status == "running" else "")]


def next_block(state: State, root: Path, payload: dict[str, Any]) -> str:
    """What every phase end prints under `Next:`. At merged and released, the closing message `next_message`
    picks; at any other status, where to open the clean session and the line(s) to paste, then, while a user
    task is ready, how many and the task file's prompt (`NEXT_YOU_FIRST_LINE`, `MESSAGE_PASTE_YOU`)."""
    message = next_message(state, root, payload)
    if message == 1:
        return close_message_one(state, root, payload, _close_hold_ids(state, root, payload))
    if message == 2:
        return close_message_two(state, root, payload)
    if message == 3:
        return close_message_three(state, root, payload)
    home = Path(state.header["home"])
    command = payload.get("next_command") or next_command(state, {})
    where = (_done_from(state, root, payload) if state.header["status"] != "intake" and command == "/roadmap:done"
             else home.as_posix())
    header = NEXT_HEADER if where == home.as_posix() else NEXT_HEADER_NEW
    lines = [header.format(where=where), *(f"  {line}" for line in next_paste_lines(state, root, payload))]
    # what the task file's "Do now" holds: the ready user tasks, never a `release` check (`render_you`)
    kinds = {g["id"]: g["kind"] for g in state.gates}
    ready = [gid for gid in payload.get("gates_ready", []) if gid in kinds and kinds[gid] != "release"]
    if ready:
        lines += [
            NEXT_YOU_FIRST_LINE.format(tasks=_count_words(len(ready), NEXT_YOU_FIRST), home=home.as_posix()),
            f"  `{MESSAGE_PASTE_YOU.format(you=_close_you(state, root, payload))}`",
        ]
    return "\n".join(lines)


def _tidy(text: str) -> str:
    """An empty placeholder leaves a trailing space or a second blank line: drop both."""
    text = re.sub(r"[ \t]+\n", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).rstrip("\n")


def parse_skipped(value: str) -> list[dict[str, str]]:
    """The librarian's `skipped:` value, `<note> (<reason>); ...` or `none`, as a list of
    {note, reason}; an item without a parenthesised reason keeps an empty one."""
    items: list[dict[str, str]] = []
    if value.strip().lower() in ("", "none"):
        return items
    for part in (p.strip() for p in value.split(";")):
        if not part:
            continue
        match = SKIPPED_ITEM_RE.match(part)
        note, reason = (match.group("note"), match.group("reason").strip()) if match else (part, "")
        items.append({"note": note.strip().strip("`"), "reason": reason})
    return items


def parse_report(text: str, kind: str = "lead") -> dict[str, Any]:
    """A subagent's closing report block (REPORT_SPECS[kind]), keys in spec order, then the
    optional keys it carries (REPORT_OPTIONAL). The last block wins: the subagent is told to
    end with it, so an earlier one is a quote or a draft. A `wiki:` line must read as its
    kickoff says; a librarian's `skipped:` comes back as a list of {note, reason}."""
    if kind not in REPORT_SPECS:
        raise RoadmapError(f"report kind {kind!r} not in {tuple(REPORT_SPECS)}")
    heading, keys = REPORT_SPECS[kind]
    optional = REPORT_OPTIONAL.get(kind, ())
    lines = text.splitlines()
    starts = [i for i, line in enumerate(lines) if line.strip() == heading]
    if not starts:
        raise RoadmapError(f"no '{heading}' block in the {kind}'s reply")
    raw: dict[str, str] = {}
    block: list[str] = []
    for line in lines[starts[-1] + 1 :]:
        stripped = line.strip()
        if stripped.startswith("## "):
            break
        block.append(stripped)
        if stripped.startswith("- "):
            key, sep, value = stripped[2:].partition(":")
            if sep and (key.strip() in keys or key.strip() in optional):
                raw[key.strip()] = value.strip()
    missing = [key for key in keys if key not in raw]
    if missing:
        raise RoadmapError(f"{kind} report missing {missing}")
    if raw["status"] not in REPORT_STATUSES:
        raise RoadmapError(f"{kind} report status {raw['status']!r} not in {REPORT_STATUSES}")
    if kind == "planner" and not CODEX_REPORT_RE.match(raw["codex"]):
        raise RoadmapError(
            f"planner report codex {raw['codex']!r}: one of `folded N, rejected M`, `off`, `failed: <reason>`"
        )
    if kind == "cut":
        for key in ("question", "recommended"):
            if len(raw[key]) > CUT_TEXT_MAX:
                raise RoadmapError(f"cut report {key} is {len(raw[key])} characters: one line of at most {CUT_TEXT_MAX}")
            if raw["status"] == "blocked" and raw[key].lower() in ("", "none"):
                raise RoadmapError(f"cut report status blocked needs a {key}: one line of at most {CUT_TEXT_MAX} characters")
    wiki = raw.get("wiki", "")
    if wiki and kind in REPORT_WIKI_RE and not REPORT_WIKI_RE[kind].match(wiki):
        raise RoadmapError(f"{kind} report wiki {wiki!r}: `{REPORT_WIKI_FORMAT[kind]}`")
    parsed: dict[str, Any] = {key: raw[key] for key in keys}
    parsed.update({key: raw[key] for key in optional if raw.get(key)})
    if kind == "lead":  # one line per gate: every one is kept, never one value per key
        links = report_look_at(block)[0]
        if links:
            parsed["look-at"] = links
    if "skipped" in parsed:
        parsed["skipped"] = parse_skipped(parsed["skipped"])
    return parsed


def parse_lead_report(text: str) -> dict[str, Any]:
    """The lead's closing `## Lead report` block."""
    return parse_report(text, "lead")


# --------------------------------------------------------------------------
# slice screens (setup): what each slice's planner starts from
# --------------------------------------------------------------------------


def effective_codex(state: State, row: dict[str, str]) -> bool:
    """Header `codex: off` turns it off everywhere; a row `codex` of yes or no wins next;
    otherwise an L slice or a contract slice gets it."""
    if state.header.get("codex", "on") == "off":
        return False
    if row.get("codex") in ("yes", "no"):
        return row["codex"] == "yes"
    return row.get("size") == "L" or row.get("contract") == "yes"


def slice_screens(state: State) -> list[dict[str, Any]]:
    """Slices the run builds (any repository), ordered by wave, then dependencies first (table
    order breaks ties)."""
    repo = [row for row in state.slices if is_work(row)]
    order = topo_order({row["id"]: split_list(row["depends-on"]) for row in repo})
    rank = {sid: index for index, sid in enumerate(order)}
    results = codex_results(state)
    items: list[dict[str, Any]] = []
    for row in sorted(repo, key=lambda r: (int(r["wave"]), rank[r["id"]])):
        parsed = parse_context_block(state.context.get(row["id"], ""))
        items.append({
            "id": row["id"], "title": row["title"], "repo": slice_repo(row), "size": row["size"], "wave": int(row["wave"]),
            "description": row.get("description", ""), "settled": parsed["settled"], "out": parsed["out"], "open_questions": parsed["open_questions"],
            "answers": parsed["answers"], "sit_in": parsed["sit_in"], "codex": effective_codex(state, row),
            "codex_result": results.get(row["id"], ""), "early_plan": _early_plan_item(state, row["id"]),
        })
    return items


def _early_plan_item(state: State, slice_id: str) -> dict[str, Any] | None:
    """`{trunk, reads, verdict}` of an early-planned slice (`verdict` null while its re-check is due), else None."""
    reads, verdict = early_plan_standing(state, slice_id)
    return None if reads is None else {**reads, "verdict": verdict}


def screens_text(items: list[dict[str, Any]]) -> str:
    """One block per slice, blocks separated by one blank line, ending in one newline. The
    heading names the slice by its title, the id beside it; a slice whose questions intake
    answered reads `Settled.` with its one-sentence description."""
    blocks: list[str] = []
    for item in items:
        heading = f"### {item['title'] or item['id']} ({item['id']}, {item['size'] or '?'})"
        if item["wave"] > 1:
            heading += f" · wave {item['wave']}"
        lines = [heading, f"Settled: {item['settled'] or '(no Context block)'}"]
        if item["out"]:
            lines.append(f"Out: {item['out']}")
        if item["answers"]:
            lines.append(" ".join(part for part in ("Settled.", item.get("description", "")) if part))
        elif item["open_questions"]:
            lines.append("Open questions:")
            lines.extend(f"  {n}. {q}" for n, q in enumerate(item["open_questions"], start=1))
        else:
            lines.append("Open questions: none. I have everything.")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) + "\n" if blocks else ""


# --------------------------------------------------------------------------
# Codex review: the prompt goes by file, the job runs in the background
# --------------------------------------------------------------------------

CODEX_POLL_S = 10.0  # between status polls of a live job
CODEX_BAD_POLL_S = 1.0  # after a status reply that is not JSON
CODEX_BAD_POLLS = 3  # consecutive bad replies before the run gives up
CODEX_CALL_TIMEOUT_S = 120  # one companion call; the run's own timeout is separate
CODEX_QUEUED_RETRIES = 2  # new jobs per call after a worker found dead while its job was still queued
CODEX_ACTIVE: tuple[str, ...] = ("queued", "running")
CODEX_TERMINAL: tuple[str, ...] = ("completed", "failed", "cancelled")
CODEX_JOB_RE = re.compile(r"started in the background as (\S+?)\.?(?=\s|$)")
CODEX_LOG_RE = re.compile(
    r"^- \d{4}-\d{2}-\d{2} \d{2}:\d{2} codex (failed )?([a-z0-9][a-z0-9-]*): (.+?)(?: \((\d+) min\))?$"
)
CODEX_STATUS_FLOOR_S = 1.0  # a status call is given at least this long, even at the limit
CODEX_SCRIPT_SUFFIXES: tuple[str, ...] = (".py", ".mjs", ".cjs", ".js")
CODEX_PREAMBLE = Template(
    "Read-only, no edits: you review the implementation plan of slice `$id` ($title, size $size) of roadmap"
    " `$slug`, in `$root`, before anyone builds it. Do not create, edit or delete any file and run no command"
    " that changes anything; read the repository only where a finding needs it.\n\n"
    "Look for what would make the plan fail or build the wrong thing: a missing or misordered step, a wrong"
    " file, path or interface, a test that proves nothing, a step that contradicts the spec, scope that"
    " collides with another slice. Skip style.\n\n"
    "Files other slices own (the plan must not claim or edit them):\n$owned\n\n"
    "Answer with numbered findings. Each names the plan task it touches, what is wrong, and the change you"
    " recommend. End with one line: `Recommended subset: <finding numbers, or none>`."
)


def codex_results(state: State) -> dict[str, str]:
    """Each slice's last planner-report `codex` value, from the Log: `codex <id>: <value>`, or
    `codex failed <id>: <reason>` read back as `failed: <reason>`."""
    results: dict[str, str] = {}
    for line in state.sections.get("Log", "").splitlines():
        match = CODEX_LOG_RE.match(line.strip())
        if match:
            failed, ident, value, _ = match.groups()
            results[ident] = f"failed: {value}" if failed else value
    return results


def codex_minutes(state: State) -> dict[str, int]:
    """Each slice's last `codex` Log line's minutes (` (<n> min)` at its end); a line without them gives none."""
    minutes: dict[str, int] = {}
    for line in state.sections.get("Log", "").splitlines():
        match = CODEX_LOG_RE.match(line.strip())
        if match:
            if match.group(4):
                minutes[match.group(2)] = int(match.group(4))
            else:
                minutes.pop(match.group(2), None)
    return minutes


def codex_prompt(state: State, root: Path, slice_id: str) -> str:
    """The review prompt: the preamble, the files other planned slices own, then the slice's spec
    and plan read whole from disk (the planner's files in `root`, committed or not)."""
    row = slice_row(state, slice_id)
    plan = find_slice_doc(root, "docs/plans", slice_id, "")
    spec = find_slice_doc(root, "docs/specs", slice_id, "-design")
    if plan is None:
        raise RoadmapError(f"no plan docs/plans/<date>-{slice_id}.md to review")
    if spec is None:
        raise RoadmapError(f"no spec docs/specs/<date>-{slice_id}-design.md to review")
    owned = [
        f"- {sid}: {', '.join(block['files_owned']) or '(none listed)'}"
        for sid, block in load_handoffs(state, root).items() if sid != slice_id
    ]
    preamble = CODEX_PREAMBLE.substitute(
        id=slice_id, title=row["title"], size=row["size"] or "?", slug=state.slug,
        root=root.resolve().as_posix(), owned="\n".join(owned) or "- none",
    )
    parts = [preamble]
    for label, path in (("SPEC", spec), ("PLAN", plan)):
        rel = path.relative_to(root).as_posix()
        body = path.read_text(encoding="utf-8-sig").rstrip("\n")
        parts.append(f"===== {label}: {rel} =====\n{body}\n===== END {label} =====")
    return "\n\n".join(parts) + "\n"


def codex_companion_cmd() -> list[str]:
    """`ROADMAP_CODEX_CMD` split on spaces, else node and the newest installed companion; [] when
    neither exists."""
    override = os.environ.get("ROADMAP_CODEX_CMD", "").split()
    if override:
        return override
    cache = config_dir() / "plugins" / "cache" / "openai-codex" / "codex"
    scripts = sorted(cache.glob("*/scripts/codex-companion.mjs")) if cache.is_dir() else []

    def version(path: Path) -> tuple[tuple[int, ...], str]:
        name = path.parents[1].name
        return tuple(int(part) for part in re.findall(r"\d+", name)), name

    return ["node", max(scripts, key=version).as_posix()] if scripts else []


def _companion_missing(cmd: list[str]) -> bool:
    """No command, an executable that is not on PATH, or a script argument that does not exist."""
    if not cmd:
        return True
    if shutil.which(cmd[0]) is None and not Path(cmd[0]).is_file():
        return True
    return any(arg.lower().endswith(CODEX_SCRIPT_SUFFIXES) and not Path(arg).is_file() for arg in cmd[1:])


def _companion(args: list[str], timeout_s: float, cwd: Path | None = None) -> tuple[int, str, str]:
    """One companion call: (returncode, stdout, stderr). Never raises: a missing program is 127,
    a call past `timeout_s` is 124, each with the cause on stderr.

    Output goes to temporary files, not pipes: `task --background` starts a detached worker that
    can inherit the call's output handles (on Windows it does), and a pipe would then stay open,
    and the call wait, until that worker ends the whole review."""
    cmd = codex_companion_cmd()
    if not cmd:
        return 127, "", "companion not found"
    # Under Git Bash (MSYS) the companion's own `taskkill /PID <n> /T /F` has `/PID` rewritten into
    # a path, so `cancel` fails and the job outlives the limit; these switches stop that rewrite.
    # POSIX shells ignore them.
    env = {**os.environ, "MSYS_NO_PATHCONV": "1", "MSYS2_ARG_CONV_EXCL": "*"}
    try:
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            try:
                proc = subprocess.run(
                    [*cmd, *args], cwd=str(cwd) if cwd else None, stdin=subprocess.DEVNULL, stdout=out,
                    stderr=err, timeout=timeout_s, env=env,
                )
            except subprocess.TimeoutExpired:
                return 124, "", f"timed out after {timeout_s:g}s"
            out.seek(0)
            err.seek(0)

            def text(handle: IO[bytes]) -> str:  # as text mode reads it: newlines become "\n"
                raw = handle.read().decode("utf-8", errors="replace")
                return raw.replace("\r\n", "\n").replace("\r", "\n")

            return proc.returncode, text(out), text(err)
    except (OSError, ValueError) as exc:
        return 127, "", str(exc) or type(exc).__name__


def _job_status(data: Any) -> str | None:
    """The job's status from `status <id> --json`: top-level `status`, or the companion's own
    `{"job": {"status": ...}}` snapshot."""
    if not isinstance(data, dict):
        return None
    value = data.get("status")
    if not isinstance(value, str) and isinstance(data.get("job"), dict):
        value = data["job"].get("status")
    return value if isinstance(value, str) and value else None


def _job_pid(data: Any) -> int | None:
    """The worker pid `status <id> --json` names: top-level `pid`, else `job.pid`; an int above 0."""
    if not isinstance(data, dict):
        return None
    for source in (data, data.get("job")):
        value = source.get("pid") if isinstance(source, dict) else None
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return value
    return None


def _worker_gone(data: Any) -> bool:
    """The one judgment of a dead worker, on a parsed `status --json` reply: True only when the job is
    queued/running and names a worker pid that `doctor.pid_running` reports as False. A terminal status,
    no pid, a pid that cannot be checked (None) or one that is running all read as not dead."""
    pid = _job_pid(data)
    if _job_status(data) not in CODEX_ACTIVE or pid is None:
        return False
    try:
        return doctor.pid_running(pid) is False
    except (OSError, ValueError, TypeError, AttributeError):  # liveness is a hint: never raise
        return False


def _tail(text: str, limit: int = 200) -> str:
    lines = [line.strip() for line in text.strip().splitlines() if line.strip()]
    return " ".join(lines[-3:])[-limit:] or "(no output)"


def codex_log_line(state: State, slice_id: str) -> str | None:
    """The slice's last `codex <id>: <value>` or `codex failed <id>: <reason>` Log line, without its stamp."""
    found: str | None = None
    for line in state.sections.get("Log", "").splitlines():
        match = CODEX_LOG_RE.match(line.strip())
        if match and match.group(2) == slice_id:
            found = f"codex {'failed ' if match.group(1) else ''}{slice_id}: {match.group(3)}"
            if match.group(4):
                found += f" ({match.group(4)} min)"
    return found


def _codex_fields(record: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in record.items() if k not in ("out", "written")}


def codex_run(
    state: State, root: Path, slice_id: str, out: Path, timeout_min: float = 15, again: bool = False
) -> dict[str, Any]:
    """One review attempt per slice. Write the prompt to `<out>.prompt.md`, start `task --background
    --prompt-file`, poll `status <job> --json` until the job leaves queued/running or `timeout_min`
    passes, then write `result <job>` to `out`. The slice's record (beside the watch file) keeps the
    job, its start and the outcome, so a second call starts no job: it returns the completed review
    again, or the first attempt's failure, or takes up a job left without an outcome and polls it to
    the first attempt's limit; a job whose named worker pid is not running is cancelled and started
    again. During polling, a job whose status is `queued` and whose worker is gone (it never ran, so nothing
    was paid; the companion can start its worker before it writes the job file) is cancelled and started
    again, whether this call started it or took it up, a restart at the take-up check counting as one, at most
    `CODEX_QUEUED_RETRIES` new jobs per call; a terminal status read at the take-up check is acted on as any
    other terminal reply, never polled or cancelled; a
    `running` job is never judged by its worker, only polled to its end or the limit. Every launch needs
    `CODEX_CALL_TIMEOUT_S` of the call's own limit left, else the call ends `failed`, `worker gone`, as does
    the last retry's dead worker. `again` starts a
    new attempt. Every degraded case is `status: failed`
    with a fixed reason; only a bad slice id raises."""
    slice_row(state, slice_id)
    call_began = time.time()
    call_limit = call_began + float(timeout_min) * 60  # this call's own limit (wall clock), for every call and launch

    def call_s_left() -> float:
        """A companion call's timeout before the limit: the time left, at least the floor, at most one call's."""
        return min(CODEX_CALL_TIMEOUT_S, max(call_limit - time.time(), CODEX_STATUS_FLOOR_S))

    out = Path(out)
    home = Path(state.header["home"])
    result: dict[str, Any] = {
        "status": "failed", "job": None, "out": out.as_posix(), "reason": None, "minutes": None,
        "repeat": False, "adopted": False,
    }

    def failed(reason: str) -> dict[str, Any]:
        return {**result, "status": "failed", "reason": reason}

    record = {} if again else codex_record_read(home, state.slug, slice_id)
    job = record["job"] if isinstance(record.get("job"), str) and record["job"] else None
    if not again:
        line = codex_log_line(state, slice_id)
        if line:
            return failed(f"Log line `{line}`: the slice was picked up")
    if not again and not job and record.get("outcome") == "failed":
        # a first attempt failed before a job id was known while a paid job may exist: it is spent
        return failed(str(record.get("reason") or "the first review failed"))
    adopting = bool(job) and not record.get("outcome")
    restart_min: float | None = None  # the time left for a job started again at the pre-check
    precheck_restarts = 0  # a restart at the pre-check counts against CODEX_QUEUED_RETRIES
    pre_status: str | None = None  # a terminal status the pre-check read: the job is not polled again
    if adopting and job:
        # the pre-check and a restart answer to this call's own limit only, never to the record's window
        pre_rc, pre_out, _ = _companion(["status", job, "--json"], call_s_left(), root)
        pre_data: Any = None
        if pre_rc == 0:
            try:
                pre_data = json.loads(pre_out)
            except ValueError:
                pre_data = None
        if _job_status(pre_data) in CODEX_TERMINAL:
            pre_status = _job_status(pre_data)
        elif _worker_gone(pre_data):
            # the process that started the job is gone and the job stays queued: start a new attempt
            _companion(["cancel", job], call_s_left(), root)
            left_s = call_limit - time.time()
            if left_s < CODEX_CALL_TIMEOUT_S:  # a launch needs one call timeout left: start nothing
                try:
                    kept_start = float(record["started"])
                except (KeyError, TypeError, ValueError):
                    kept_start = time.time()
                codex_record_write(
                    home, state.slug, slice_id, out, **{
                        **_codex_fields(record), "outcome": "failed", "reason": "worker gone",
                        "minutes": max(1, math.ceil((time.time() - kept_start) / 60)),
                    },
                )
                return failed("worker gone")
            restart_min = left_s / 60
            precheck_restarts = 1
            adopting, record, job = False, {}, None
    if job and not adopting:
        first = {**result, "job": job, "minutes": record.get("minutes")}
        kept = Path(str(record.get("out", "")))
        if record.get("outcome") == "completed" and kept.is_file():
            try:
                if kept.resolve() != out.resolve():
                    out.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(kept, out)
                    codex_record_write(home, state.slug, slice_id, out, **_codex_fields(record))
            except OSError as exc:
                return {**first, "status": "failed", "reason": f"findings not copied: {exc}"}
            return {**first, "status": "completed", "repeat": True}
        reason = record.get("reason") or (
            f"the first review completed but its findings file is gone ({kept.as_posix()})"
            if record.get("outcome") == "completed" else f"the first review ended {record.get('outcome')}"
        )
        return {**first, "status": "failed", "reason": reason}

    attempt: dict[str, Any] = {}
    if adopting:
        try:
            started = float(record["started"])
            limit_min = float(record["limit_min"])
        except (KeyError, TypeError, ValueError):
            started, limit_min = time.time(), float(timeout_min)
        attempt = _codex_fields(record)
        result.update(job=job, adopted=True)
    else:
        started, limit_min = time.time(), float(timeout_min)
    window_end = started + limit_min * 60  # a taken-up job is polled to the sooner of its window and this call's limit
    if adopting and call_limit < window_end:
        limit_min = max(0.0, (call_limit - started) / 60)
        window_end = call_limit
    deadline = time.monotonic() + max(0.0, window_end - time.time())

    def save(**fields: Any) -> None:
        attempt.update(fields)
        codex_record_write(home, state.slug, slice_id, out, **attempt)

    def end(status: str, reason: str | None) -> dict[str, Any]:
        minutes = max(1, math.ceil((time.time() - started) / 60)) if result["job"] else None
        if result["job"]:
            save(outcome=status, reason=reason, minutes=minutes)
        return {**result, "status": status, "reason": reason, "minutes": minutes}

    def launch(left_min: float | None = None) -> dict[str, Any] | None:
        """Start a new job (a first call, or a restart after a dead worker); a failed dict when it cannot.
        `left_min` is the time left of this call's own limit when a poll restarts the job."""
        nonlocal started, limit_min, deadline, job
        started, limit_min = time.time(), float(timeout_min) if left_min is None else left_min
        deadline = time.monotonic() + max(0.0, started + limit_min * 60 - time.time())
        save()  # the watcher sees `out` from here; a record without a job allows a run
        try:
            text = codex_prompt(state, root, slice_id)
        except (RoadmapError, OSError, ValueError) as exc:
            return failed(str(exc))
        prompt = Path(f"{out}.prompt.md")
        try:
            prompt.parent.mkdir(parents=True, exist_ok=True)
            _write_text(prompt, text, "\n")
            if out.is_file():
                out.unlink()  # an earlier run's result must never read as this one's
        except OSError as exc:
            return failed(f"prompt file not written: {exc}")
        if _companion_missing(codex_companion_cmd()):
            return failed("companion not found")
        # the task call is never cut below one call timeout: a slow one must not strand a paid job
        rc, stdout, stderr = _companion(["task", "--background", "--prompt-file", str(prompt)], CODEX_CALL_TIMEOUT_S, root)
        if rc == 124:  # the call timed out: a paid job may exist, so this attempt is spent
            reason = f"task exited {rc}: {_tail(stderr or stdout)}"
            save(outcome="failed", reason=reason)
            return failed(reason)
        if rc != 0:
            return failed(f"task exited {rc}: {_tail(stderr or stdout)}")
        match = CODEX_JOB_RE.search(stdout)  # "...started in the background as <job>."
        if not match:
            save(outcome="failed", reason="no job id in task output")  # a paid job may exist: the attempt is spent
            return failed("no job id in task output")
        job = match.group(1)
        result["job"] = job
        save(job=job, started=started, limit_min=limit_min)  # before the first poll
        return None

    if not adopting:
        failure = launch(restart_min)
        if failure:
            return failure
    else:
        save()
    bad = 0
    queued_retries = precheck_restarts
    status: str | None = pre_status
    while pre_status is None:
        # a status call never runs past the limit: its timeout is the time left (at least a floor)
        left = deadline - time.monotonic()
        call_s = min(CODEX_CALL_TIMEOUT_S, max(left, CODEX_STATUS_FLOOR_S))
        rc, stdout, _ = _companion(["status", str(job), "--json"], call_s, root)
        status = None
        data: Any = None
        if rc == 0:
            try:
                data = json.loads(stdout)
            except ValueError:
                data = None
            status = _job_status(data)
        # only a job still queued is judged by its worker (it never ran), even past the window; a running one never is
        gone = status == "queued" and _worker_gone(data)
        if (status is None or (status in CODEX_ACTIVE and not gone)) and deadline - time.monotonic() <= 0:
            # the limit passed (a status call cut at the limit lands here): the one call allowed past it
            _companion(["cancel", str(job)], CODEX_CALL_TIMEOUT_S, root)
            return end("timeout", f"timeout after {limit_min:g} min")
        if status is None:
            bad += 1
            if bad >= CODEX_BAD_POLLS:
                return end("failed", "status output not JSON")
            wait = CODEX_BAD_POLL_S
        elif status in CODEX_TERMINAL or status not in CODEX_ACTIVE:
            # completed, failed or cancelled; an unknown status that is not active ends it too
            break
        elif gone:
            # the worker is gone while the job is still queued: it never ran (nothing was paid). Cancel it and
            # start it again, this call's own job or a taken-up one, at most CODEX_QUEUED_RETRIES times, each
            # launch needing one call timeout left of this call's own limit.
            _companion(["cancel", str(job)], call_s_left(), root)
            left_s = call_limit - time.time()
            if queued_retries >= CODEX_QUEUED_RETRIES or left_s < CODEX_CALL_TIMEOUT_S:
                return end("failed", "worker gone")
            queued_retries += 1
            attempt.clear()
            result.update(job=None, adopted=False)
            failure = launch(left_s / 60)
            if failure:
                return failure
            bad = 0
            continue
        else:
            bad = 0
            wait = CODEX_POLL_S
        time.sleep(min(wait, max(0.0, deadline - time.monotonic())))
    if status != "completed":
        return end("failed", f"job {status}")
    rc, stdout, _ = _companion(["result", str(job)], CODEX_CALL_TIMEOUT_S, root)
    if rc != 0:
        return end("failed", f"result exited {rc}")
    if not stdout.strip():
        return end("failed", "empty result")
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        _write_text(out, stdout, "\n")
    except OSError as exc:
        return end("failed", f"result not written: {exc}")
    return end("completed", None)


def record_report(cwd: Path, kind: str, parsed: dict[str, Any], slug: str | None) -> bool:
    """From home only, best effort: a planner report's `codex` value lands in the Log as
    `codex <id>: <value>`, or `codex failed <id>: <reason>`; a lead's or planner's `model` lands
    in the slice's `model` cell; its optional `wiki` measure lands in the Log as
    `wiki <kind> <id>: <value>`; a lead's optional `flaky` ids land in the Log as `flaky <id>: <ids>`.
    Anywhere else (no repository, no state file, not home, a slice the state does not name) nothing is
    written."""
    if kind not in ("planner", "lead"):
        return False
    try:
        root = _root(cwd)
        state = load_state(root, slug)
        home = Path(state.header["home"])
        if not (home.is_dir() and gs._same_path(home, root)):
            return False
        row = slice_row(state, parsed["slice"])
    except (RoadmapError, gs.GitStateError, OSError, ValueError):
        return False
    changed = False
    model = parsed.get("model", "")
    if model and model != row["model"]:
        try:
            row["model"] = check_value("slice", "model", model)
            changed = True
        except RoadmapError:
            pass
    if kind == "planner":
        value = parsed["codex"]
        if value.startswith("failed:"):
            line = f"codex failed {row['id']}: {value[len('failed:'):].strip()}"
        else:
            line = f"codex {row['id']}: {value}"
        kept = codex_record_read(home, state.slug, row["id"]).get("minutes")
        if isinstance(kept, int) and not isinstance(kept, bool) and kept > 0:
            line += f" ({kept} min)"
        append_log(state, line)
        changed = True
    if parsed.get("wiki"):
        append_log(state, f"wiki {kind} {row['id']}: {parsed['wiki']}")
        changed = True
    if kind == "lead" and parsed.get("flaky") and _record_flaky_ids(state, row["id"], parsed["flaky"]):
        changed = True
    if kind == "lead" and parsed["status"] == "done" and _record_look_at(state, row["id"], parsed):
        changed = True
    if changed:
        save_state(state)
    return changed


def _whole_ids(items: list[str]) -> list[str]:
    """Test ids for one Log line, each neutralised: the whole ids that fit in AGENT_REPORT_MAX characters when
    comma-joined, in order; the rest are dropped (a chopped id would match no failing test)."""
    kept: list[str] = []
    for item in items:
        item = neutralise_report_text(item)
        if len(item) < AGENT_REPORT_MAX and len(", ".join([*kept, item])) <= AGENT_REPORT_MAX:
            kept.append(item)
    return kept


def _record_flaky_ids(state: State, slice_id: str, value: str) -> bool:
    """A lead report's `- flaky:` ids go into the Log as `flaky <id>: <ids>`, each neutralised, never refused
    (a refused report would strand a finished slice). The line holds the whole ids that fit in
    AGENT_REPORT_MAX characters, in order, and drops the rest: a chopped id would match no failing test.
    `none` is written only when an earlier line names ids for the slice, so that its ids are cleared."""
    if neutralise_report_text(value).lower() == "none":
        if slice_id not in flaky_of(state):
            return False
        ids = "none"
    else:
        kept = _whole_ids(split_list(value))
        if not kept:
            return False
        ids = ", ".join(kept)
    append_log(state, f"flaky {slice_id}: {ids}")
    return True


def _record_look_at(state: State, slice_id: str, parsed: dict[str, Any]) -> bool:
    """A done lead's `look-at` lines go into the Log as `look-at <gate-id>: <value>`, each value
    checked as a free value; one line names the gates this slice's merge makes ready that are left
    without a link. Never a refusal: a refused lead report would strand a finished slice. A value
    that is refused is not written, and the gap line says so without repeating it."""
    known = {gate["id"] for gate in state.gates}
    mine = {gate["id"] for gate in look_at_gates(state, slice_id)}
    accepted: set[str] = set()
    refused: list[str] = []
    for entry in parsed.get("look-at", []):
        if entry["gate"] not in known:
            refused.append(f"{entry['gate']} (no such gate)")
            continue
        if entry["gate"] not in mine:
            refused.append(f"{entry['gate']} (not a gate this slice makes ready)")
            continue
        try:
            value = check_free_value(entry["value"], "look-at")
        except RoadmapError:
            refused.append(f"{entry['gate']} (value refused)")
            continue
        if not look_at_value_ok(value):
            refused.append(f"{entry['gate']} (value refused)")
            continue
        append_log(state, f"look-at {entry['gate']}: {_look_at_in_home(state, slice_id, value)}")
        accepted.add(entry["gate"])
    without = [gate["id"] for gate in look_at_gates(state, slice_id) if gate["id"] not in accepted]
    if without or refused:
        parts = [f"no link for {', '.join(without)}"] if without else []
        if refused:
            parts.append("not recorded: " + ", ".join(refused))
        append_log(state, f"link gap {slice_id}: " + "; ".join(parts))
    return bool(accepted or without or refused)


def _look_at_in_home(state: State, slice_id: str, value: str) -> str:
    """The Log value of a lead's checked look-at path: for a slice of another repository whose home is
    known, the absolute path under that home (forward slashes, `./` dropped), so a gate that waits for
    slices of several repositories still points into the right one. A slice of the owning repository, a
    home that is empty or not absolute, a URL and `none` keep the value as the lead gave it."""
    if value == LOOK_AT_NONE or LOOK_AT_URL_RE.fullmatch(value):
        return value
    try:
        name = slice_repo(slice_row(state, slice_id))
    except RoadmapError:
        return value
    repo = next((r for r in state.repos if r["name"] == name), None) if name else None
    home = repo["home"].replace("\\", "/").rstrip("/") if repo is not None else ""
    if not home or not LOOK_AT_ABSOLUTE_RE.match(home):
        return value
    rel = value.replace("\\", "/")
    rel = rel[2:] if rel.startswith("./") else rel
    try:
        return check_free_value(f"{home}/{rel}", "look-at")
    except RoadmapError:
        return value


# --------------------------------------------------------------------------
# branch collisions (setup): a slice whose branch already exists gets a new id
# --------------------------------------------------------------------------


def branch_taken(slice_id: str, root: Path, remote: bool) -> bool:
    """A local `feature/<id>`; with ``remote``, also one on origin. A failed `ls-remote` is
    refused, never read as "free"."""
    names = (f"feature/{slice_id}",)
    if any(gs._git(["show-ref", "--verify", "--quiet", f"refs/heads/{name}"], root).returncode == 0 for name in names):
        return True
    if not remote:
        return False
    proc = gs._git(["ls-remote", "--heads", "origin", *names], root, timeout=gs.FETCH_TIMEOUT)
    if proc.returncode != 0:
        raise RoadmapError(
            f"git ls-remote origin failed: {proc.stderr.strip()}; set ROADMAP_NO_FETCH=1 to check local branches only"
        )
    return bool(proc.stdout.strip())


def rename_slice(state: State, old: str, new: str) -> None:
    """The slice id, every depends-on and plan-after list, every gate's blocks,
    handoff-blocks and ready-when, and the Context key."""
    validate_id(new)
    row = slice_row(state, old)
    if any(other["id"] == new for other in (*state.slices, *state.gates)):
        raise RoadmapError(f"cannot rename {old} to {new}: id {new!r} already exists")

    def swap(value: str) -> str:
        parts = split_list(value)
        return ", ".join(new if part == old else part for part in parts) if old in parts else value

    row["id"] = new
    for other in state.slices:
        for key in ("depends-on", "plan-after"):
            other[key] = swap(other[key])
    for gate in state.gates:
        for key in ("blocks", "handoff-blocks"):
            gate[key] = swap(gate[key])
        kind, ids = parse_ready_when(gate.get("ready-when", ""))
        if old in ids:
            gate["ready-when"] = format_ready_when(kind, [new if sid == old else sid for sid in ids])
    if old in state.context:
        state.context = {(new if key == old else key): body for key, body in state.context.items()}


def resolve_collisions(state: State, root: Path, remote: bool) -> dict[str, str]:
    """Rename each undispatched work slice whose branch is taken to `<id>-r<N>`, the smallest
    N >= 2 whose id is free, valid and has no branch. An other-repo slice's branches are looked
    up in that repository's path. A dispatched slice (base-sha set) owns its branch and is
    never renamed."""
    renamed: dict[str, str] = {}
    for row in list(state.slices):
        old = row["id"]
        if not is_work(row) or row["base-sha"]:
            continue
        name = slice_repo(row)
        where = Path(repo_row(state, name)["path"]) if name else root
        if not branch_taken(old, where, remote):
            continue
        ids = {other["id"] for other in (*state.slices, *state.gates)}
        number = 2
        while True:
            new = f"{old}-r{number}"
            if not ID_RE.match(new):
                raise RoadmapError(f"slice {old}: branch exists and {new!r} is longer than 40 chars; rename it by hand")
            if new not in ids and not branch_taken(new, where, remote):
                break
            number += 1
        rename_slice(state, old, new)
        renamed[old] = new
    return renamed


# --------------------------------------------------------------------------
# parser / main
# --------------------------------------------------------------------------


# --------------------------------------------------------------------------
# trunk baseline: the failures the trunk already had when a wave started
# --------------------------------------------------------------------------

# a failing test's id per output line: pytest's short summary (`FAILED <id>`, or `ERROR <id>`
# for a collection or fixture error), then vitest
PYTEST_SUMMARY_RE = re.compile(r"^(FAILED|ERROR) (\S.*)$")
# an ERROR summary id: one path token holding `::` or ending `.py`, maybe a `[...]` param suffix.
# A captured-log line (`ERROR    root:x.py:5 msg`) is not one, its text changes per run.
PYTEST_ERROR_ID_RE = re.compile(r"^(?:[^\s\[]*::[^\s\[]*|[^\s\[]*\.py)(?:\[.*\])?$")
VITEST_FAILURE_RE = re.compile(r"^\s*(?:✗|×|FAIL)\s+(.+?)\s*$")


def _summary_id(rest: str) -> str:
    """The node id that opens a pytest summary line's text: up to the first ` - ` outside
    brackets, so `test_b[a - b] - AssertionError` keeps `test_b[a - b]` whole."""
    depth = 0
    for index, char in enumerate(rest):
        if char == "[":
            depth += 1
        elif char == "]" and depth:
            depth -= 1
        elif depth == 0 and rest.startswith(" - ", index):
            return rest[:index]
    return rest


def failure_ids(text: str) -> list[str]:
    """Failing test ids in order of first appearance. A `,` inside an id (a parametrized
    pytest id) becomes `;`, so `baseline-failures` stays one comma list."""
    ids: list[str] = []
    for line in text.splitlines():
        ident = ""
        summary = PYTEST_SUMMARY_RE.match(line)
        if summary:
            ident = _summary_id(summary.group(2)).strip()
            if summary.group(1) == "ERROR" and not PYTEST_ERROR_ID_RE.match(ident):
                ident = ""
        else:
            vitest = VITEST_FAILURE_RE.match(line)
            ident = vitest.group(1).strip() if vitest else ""
        ident = ident.replace(",", ";")
        if ident and ident not in ids:
            ids.append(ident)
    return ids


# the shell's own line for a check command it could not start, naming the command's first word:
# bash, sh, dash and zsh (`command not found`, `not found`, a missing path), cmd.exe, PowerShell
NOT_STARTED_RES = (
    re.compile(r"^(?:\S+: )*(?:line \d+: )?(\S+): (?:command )?not found$"),
    re.compile(r"^(?:\S+: )*command not found: (\S+)$"),
    re.compile(r"^\S*sh: (?:\S+: )*(?:line \d+: )?(\S+): No such file or directory$"),
    re.compile(r"^\S*sh: (?:\S+: )*no such file or directory: (\S+)$"),
    re.compile(r"^'(\S+)' is not recognized as an internal or external command"),
    re.compile(r"^(?:\S+ : )?The term '(\S+)' is not recognized as the name of a cmdlet"),
)
# the Windows Store `python` stub's line: it counts only as the output's first line, or with the
# stub's own exit (9009, which Git Bash reports as 49), since a test run that itself starts
# `python` on such a machine prints it too
STORE_STUB_RE = re.compile(r"^(Python) was not found; run without arguments to install from the Microsoft Store")
STORE_STUB_CODES = (9009, 49)
# the exit codes of a command that never started: the shells' 126 and 127, and Windows' 9009
NOT_STARTED_CODES = (126, 127, 9009)


def check_not_started(text: str, code: int | None) -> str:
    """Why a check command never ran, '' when it ran: exit 126, 127 or 9009, or a non-zero (or
    unknown) exit whose last lines hold a not-found line and no failing test id. The Store
    stub's line counts as the first line of the output, or in the last lines at exit 9009 or 49."""
    if code == 0:
        return ""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    tail = lines[-5:]
    word = next((m.group(1) for line in tail for r in NOT_STARTED_RES for m in [r.match(line)] if m), "")
    stub_lines = tail if code in STORE_STUB_CODES else lines[:1]
    word = word or next((m.group(1) for line in stub_lines for m in [STORE_STUB_RE.match(line)] if m), "")
    if code not in NOT_STARTED_CODES and not (word and not failure_ids(text)):
        return ""
    found = f": `{word}` was not found here" if word else ""
    other = {"python": "python3", "python3": "python"}.get(word)
    hint = f", for example `{other}` in place of `{word}`" if other else ""
    return (
        f"the check command could not start{found} (exit {'unknown' if code is None else code}). "
        f"Fix: install it or correct the command (`set header \"setup-checks=<command>\"`){hint}; nothing was recorded"
    )


def baseline_compare(state: State, ids: list[str]) -> dict[str, list[str]]:
    """Split a run's failures into those the trunk baseline already had and the new ones."""
    known = set(split_list(state.header["baseline-failures"]))
    return {"new": [i for i in ids if i not in known], "known": [i for i in ids if i in known]}


def store_baseline(state: State, ids: list[str]) -> None:
    """The trunk baseline of the header wave: the ids in `baseline-failures` and the `baseline:` Log line. One
    writer for `baseline capture` and `baseline reuse`, so the two lines cannot differ; the caller saves."""
    state.header["baseline-failures"] = ", ".join(ids)
    append_log(state, f"baseline: {len(ids)} known failures (wave {state.header['wave'] or '1'})")


BASELINE_LINE_RE = re.compile(LOG_STAMP + r"baseline: \d+ known failures \(wave ([1-9]\d*)\)$")
REUSE_PATH_PREFIXES = ("docs/specs/", "docs/plans/")


def _reuse_path_ok(path: str) -> bool:
    return is_bookkeeping(path) or path.startswith(REUSE_PATH_PREFIXES)


def baseline_reuse(state: State, root: Path) -> dict[str, Any]:
    """`baseline reuse`: take the header wave's baseline from the previous wave's integration, whose last full run
    is the copy `integrate tip` kept. Agrees only when: the policy is `integrate`; the wave is 2 or more; no
    `baseline:` line is written for it yet; the previous wave's integration landed and its last tip line passed;
    the copy `<runfiles>/integrate-w<N-1>-tip.txt` is there; that tip is a commit in home; and the home checkout
    (HEAD and the working tree, which the checks read) differs from it in bookkeeping, spec and plan paths only.
    Reused: `{reused: true, failures, wave, from_wave, sha}` after the same two writes as `baseline capture` and a
    `baseline reused from integration wave <N-1> at <sha>` line. Otherwise `{reused: false, reason}`, nothing written."""
    def refuse(reason: str) -> dict[str, Any]:
        return {"reused": False, "reason": reason}

    if state.header["merge-policy"] != "integrate":
        return refuse(f"the merge policy is {state.header['merge-policy']}, not integrate: no integration run to reuse")
    wave = int(state.header["wave"] or "1")
    if wave < 2:
        return refuse(f"wave {wave} has no earlier integration to reuse")
    taken = False
    for line in _log_lines(state):
        if TUNE_ROUND_LOG_RE.match(line):
            taken = False
            continue
        found = BASELINE_LINE_RE.match(line)
        taken = taken or (found is not None and int(found.group(2)) == wave)
    if taken:
        return refuse(f"wave {wave} already has a baseline line: it was captured")
    previous = wave - 1
    read = integration_steps(state, previous)
    if read is None or read["landed"] is None:
        return refuse(f"the integration PR of wave {previous} has not landed")
    tip = read["tip"]
    if tip is None:
        return refuse(f"wave {previous}'s integration has no tip line")
    if tip["verdict"] != "passed":
        return refuse(f"wave {previous}'s last tip run failed, so it is no baseline")
    out = roadmap_runfiles(state, root) / f"integrate-w{previous}-tip.txt"
    if not out.is_file():
        return refuse(f"the output file {out.as_posix()} of wave {previous}'s last tip run is gone")
    sha = tip["sha"]
    if not gs._git_out(["rev-parse", "--verify", "--quiet", f"{sha}^{{commit}}"], root):
        return refuse(f"the tip {sha} is not a commit in home")
    diff = gs._git(["diff", "--no-renames", "--name-only", sha, "HEAD"], root)
    if diff.returncode != 0:
        return refuse(f"git diff against the tip {sha} failed")
    changed = [path for path in diff.stdout.splitlines() if path and not _reuse_path_ok(path)]
    if changed:
        return refuse(f"the trunk differs from wave {previous}'s tip in code: {', '.join(changed[:5])}")
    status = gs._git(["status", "--porcelain", "--untracked-files=all"], root)
    if status.returncode != 0:
        return refuse("git status failed in home")
    dirty = [
        path for entry in status.stdout.splitlines() if len(entry) > 3
        for path in entry[3:].split(" -> ") if not _reuse_path_ok(path.strip('"'))
    ]
    if dirty:
        return refuse(f"home has uncommitted changes in code: {', '.join(dirty[:5])}")
    ids = failure_ids(out.read_text(encoding="utf-8", errors="replace"))
    store_baseline(state, ids)
    append_log(state, f"baseline reused from integration wave {previous} at {sha}")
    save_state(state)
    return {"reused": True, "failures": ids, "wave": wave, "from_wave": previous, "sha": sha}


def record_flaky(state: State, ids: list[str], now: datetime | None = None) -> list[str]:
    """Append `- <YYYY-MM-DD HH:MM> <id>` to the Flaky section for each id not listed there yet."""
    body = state.sections.get("Flaky", "").rstrip("\n")
    listed = {parts[3] for parts in (line.split(" ", 3) for line in body.splitlines()) if len(parts) == 4}
    stamp = (now or datetime.now()).strftime("%Y-%m-%d %H:%M")
    added = [i for i in dict.fromkeys(ids) if i not in listed]
    lines = [body] if body else []
    lines.extend(f"- {stamp} {i}" for i in added)
    state.sections["Flaky"] = "\n".join(lines)
    return added


# --------------------------------------------------------------------------
# board: roadmap_board.py, started detached and stopped by its own pid
# --------------------------------------------------------------------------

BOARD_SCRIPT = Path(__file__).resolve().parent / "roadmap_board.py"
BOARD_START_TIMEOUT = 15.0
BOARD_NO_LINE = "board did not report its startup line"
BOARD_STDERR_TAIL = 4000  # characters of the board's stderr a failed start reports, its last ones
BOARD_FOLDER = "board"  # the board's folder in the data folder: its working folder, and its frozen views
BOARD_FOLDER_NO_DATA = "roadmap-board"  # the same folder in the temp folder, when no data folder is known


def board_dir() -> Path:
    """The board's folder, created: `<data>/board`, or `<temp>/roadmap-board` when no data folder is known (a
    hand-run command without `--data`). Never home and never a checkout: the board runs here, so Windows can
    remove home while it runs, and `board freeze` writes the final view here."""
    try:
        folder = data_dir() / BOARD_FOLDER
    except RoadmapError:
        folder = Path(tempfile.gettempdir()) / BOARD_FOLDER_NO_DATA
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def board_frozen_file(folder: Path, slug: str) -> Path:
    """Where `board freeze` leaves a roadmap's final view: `<board folder>/<slug>-frozen.json`."""
    return folder / f"{slug}-frozen.json"


def read_startup_line(stream: IO[str], timeout: float) -> dict[str, Any]:
    """The board's one JSON startup line, read on a daemon thread joined with `timeout`
    (Windows `select` does not take pipes). It must hold `url` (a string) and `pid` (an int).
    A timeout, EOF or bad JSON raises RoadmapError; so does the board's own `{"error": ...}`
    line, with its text."""
    box: list[str] = []

    def reader() -> None:
        try:
            box.append(stream.readline())
        except (OSError, ValueError):
            pass

    thread = threading.Thread(target=reader, daemon=True)
    thread.start()
    thread.join(timeout)
    if thread.is_alive() or not box or not box[0].strip():
        raise RoadmapError(BOARD_NO_LINE)
    try:
        line = json.loads(box[0])
    except ValueError as exc:
        raise RoadmapError(BOARD_NO_LINE) from exc
    if isinstance(line, dict) and isinstance(line.get("error"), str) and line["error"].strip():
        raise RoadmapError(f"board failed to start: {line['error'].strip()}")
    if not isinstance(line, dict) or not isinstance(line.get("url"), str) or not line["url"]:
        raise RoadmapError(BOARD_NO_LINE)
    pid = line.get("pid")
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        raise RoadmapError(BOARD_NO_LINE)
    return line


def board_no_line(proc: subprocess.Popen[str]) -> str:
    """BOARD_NO_LINE with what the board left behind: its exit code, or `still running` (it is
    then terminated), and the tail of its stderr when it wrote any (a traceback, or the stack
    dump of a stalled startup)."""
    try:
        how = f"exit code {proc.wait(timeout=1)}"
    except subprocess.TimeoutExpired:
        how = "still running"
        proc.terminate()
    box: list[str] = []

    def reader() -> None:
        try:
            if proc.stderr is not None:
                box.append(proc.stderr.read())
        except (OSError, ValueError):
            pass

    # read on a thread: a child the board started (a venv launcher's interpreter) may hold the pipe
    thread = threading.Thread(target=reader, daemon=True)
    thread.start()
    thread.join(5)
    err = box[0].strip() if box else ""
    if len(err) > BOARD_STDERR_TAIL:
        err = "..." + err[-BOARD_STDERR_TAIL:]
    return f"{BOARD_NO_LINE} ({how})" + (f"; its stderr: {err}" if err else "")


# the static files the board serves (the whitelist in roadmap_board.py), part of its build
BOARD_STATIC_FILES: tuple[str, ...] = ("board/index.html", "board/board.css", "board/board.js")


def board_build_files() -> list[tuple[str, Path]]:
    """What a board's build is hashed from, as `(name, path)`: every `.py` beside the board script (the board
    runs `gather_status` in-process, so `roadmap_state.py` and the modules it imports are part of the board:
    `doctor`, `settings`, `plugin_paths`, and the script itself), the static files it serves, and the roadgit
    `gitstate.py` this process loaded."""
    base = BOARD_SCRIPT.parent
    files = [(path.name, path) for path in sorted(base.glob("*.py"))]
    files += [(name, base / name) for name in BOARD_STATIC_FILES]
    loaded = getattr(gs, "__file__", None)
    if loaded:
        files.append(("roadgit/gitstate.py", Path(loaded)))
    return files


def board_build() -> str:
    """The build of the board on disk: a hash of `board_build_files` (line ends normalised, so a checkout's
    setting never changes it). `/api/state` names it; `board start` replaces a board of another build."""
    digest = hashlib.sha256()
    for name, path in board_build_files():
        try:
            data = path.read_bytes().replace(b"\r\n", b"\n")
        except OSError:
            data = b""
        digest.update(name.encode("utf-8") + b"\0" + data + b"\0")
    return digest.hexdigest()[:16]


# the board's own path for the tools' checks (`board_alive`, `board_build_of`): it never counts as an open tab
BOARD_CHECK_PATH = "api/alive"


def _board_answer(url: str, timeout: float) -> str | None:
    """The body of the board's 200 answer to its check path (BOARD_CHECK_PATH); a board of an older build, which
    answers that path 404, is asked `api/state` instead (it counts no tabs). None when neither answers 200 (a
    timeout, a refused connection, another error). Proxies are bypassed: the board is on 127.0.0.1."""
    base = url if url.endswith("/") else url + "/"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for path in (BOARD_CHECK_PATH, "api/state"):
        try:
            with opener.open(base + path, timeout=timeout) as response:
                if response.status != 200:
                    return None
                return response.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            exc.close()
            if exc.code == 404 and path == BOARD_CHECK_PATH:
                continue
            return None
        except (OSError, ValueError, http.client.HTTPException):
            return None
    return None


def board_build_of(url: str, slug: str, timeout: float = 2.0) -> str | None:
    """The `build` the board at `url` names (`_board_answer`): the string; "" when it answers with this slug and
    names none (a board of an older version: a definite other build); None when the answer cannot be read (a
    timeout, a refused connection, bad JSON, another slug): unknown, never a reason to replace."""
    body = _board_answer(url, timeout)
    if body is None or f'"{slug}"' not in body:
        return None
    try:
        data = json.loads(body)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    build = data.get("build")
    return build if isinstance(build, str) else ""


def board_alive(url: str, slug: str, timeout: float = 2.0, pid: int | None = None) -> bool:
    """The board at `url` answers its check path (`_board_answer`) and the body holds `"<slug>"`, quotes
    included. With `pid`, the body is also a JSON object whose `pid` (the server's own) equals it."""
    body = _board_answer(url, timeout)
    if body is None or f'"{slug}"' not in body:
        return False
    if pid is None:
        return True
    try:
        data = json.loads(body)
    except ValueError:
        return False
    return isinstance(data, dict) and type(data.get("pid")) is int and data["pid"] == pid


def board_frozen_alive(url: str, slug: str, timeout: float = 2.0) -> bool:
    """The board at `url` answers its check path for this slug and says every roadmap it shows is frozen. An older
    board, which names no `frozen`, never is."""
    body = _board_answer(url, timeout)
    if body is None or f'"{slug}"' not in body:
        return False
    try:
        data = json.loads(body)
    except ValueError:
        return False
    return isinstance(data, dict) and data.get("frozen") is True


BOARD_HOSTS = ("127.0.0.1", "localhost", "::1")


def board_url_ok(url: str) -> bool:
    """A board address the tools may request: `http`, a loopback host, no user part; any port
    (`board start --port` takes any)."""
    try:
        parts = urllib.parse.urlsplit(url)
        parts.port  # a port that is no number raises ValueError
    except ValueError:
        return False
    return parts.scheme == "http" and "@" not in parts.netloc and parts.hostname in BOARD_HOSTS


def board_pid_ok(pid: str) -> bool:
    """A board pid the tools may signal: ASCII digits, above 1 (0 is the caller's own process
    group on POSIX, 1 is init)."""
    # bounded: a cell of thousands of digits would make int() raise (the int digit limit)
    return re.fullmatch(r"[0-9]{1,10}", pid) is not None and int(pid) > 1


def board_header(state: State) -> tuple[str, int | None]:
    """The recorded board as the tools may use it: (url, pid). The header sits in a committed file a pull
    request or an agent can change, so a url or a pid that `board_url_ok` / `board_pid_ok` refuse reads as
    no board, ("", None): never requested, never signalled, never shown, and no error. An empty pid beside a
    good url is a board whose pid is not known: (url, None)."""
    url, pid = state.header.get("board-url", ""), state.header.get("board-pid", "")  # the board reads older headers too
    if not url or not board_url_ok(url) or (pid and not board_pid_ok(pid)):
        return "", None
    return url, int(pid) if pid else None


def _board_pid(state: State) -> int | None:
    return board_header(state)[1]


def no_display() -> bool:
    """Linux with neither DISPLAY nor WAYLAND_DISPLAY set (an SSH session, a server): the only
    browser left is a console one, which would hold the terminal until it exits."""
    return (doctor.platform().startswith("linux")
            and not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"))


def open_in_browser(url: str, opener: Callable[..., bool]) -> tuple[bool, str]:
    """Best effort: `opener(url, new=2)`, a new tab on `url`. (opened, why not); `why` is ""
    when opened. Whether to open at all is the caller's call. On Linux without a display the
    opener is never called: that is reported as no browser answering, like a failed open."""
    if no_display():
        return False, "no browser answered (no display: DISPLAY and WAYLAND_DISPLAY are unset)"
    try:
        if opener(url, new=2):
            return True, ""
        return False, "no browser answered"
    except (webbrowser.Error, OSError) as exc:
        return False, str(exc) or type(exc).__name__


BOARD_LOCK_WAIT_S = BOARD_START_TIMEOUT + 15.0  # a second session waits out the first one's start, and its stop
BOARD_STOP_WAIT_S = 5.0
BOARD_BUILD_RETRY_S = 6.0  # the second try at reading a board's build, after a slow first answer


def _board_lock_path(path: Path) -> Path:
    """The lock of one roadmap's board, in the temp folder like the state file's lock (nothing is written
    into any repository), named by a hash of the state file's resolved path."""
    key = os.path.normcase(path.resolve().as_posix())
    folder = Path(tempfile.gettempdir()) / "roadmap-locks"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / ("board-" + hashlib.sha1(key.encode("utf-8")).hexdigest() + ".lock")


def _board_header_from_disk(state: State) -> None:
    """Under the lock: what another session recorded for the board since this state was loaded (its
    `board-url` and `board-pid`), so a second start finds the board the first one started."""
    if state.path is None:
        return
    try:
        disk = parse_state(state.path.read_text(encoding="utf-8-sig"), str(state.path))
    except (RoadmapError, OSError, ValueError):
        return
    if disk.header["board-url"]:  # a board another session stopped meanwhile is found not to answer, below
        for key in ("board-url", "board-pid"):
            state.header[key] = disk.header[key]


def board_start(state: State, port: int | None) -> dict[str, Any]:
    """Reuse the recorded board while it answers with this slug and this script's build; a board of another
    build (or of none: an older version) is stopped through `board_stop`'s checks and replaced. Otherwise
    spawn roadmap_board.py detached, read its startup line and record its `url` and `pid`. The pid is the
    server's own, never the Popen pid (a Windows venv python.exe is a launcher). The check, the stop, the
    start and the save run under one lock (the board's, in the temp folder), so two sessions never both
    replace it: the second finds the first's board. The lock is skipped only when the temp folder cannot
    hold it; a lock busy past BOARD_LOCK_WAIT_S is an error."""
    fd: int | None = None
    held = False
    if state.path is not None:
        try:
            fd = os.open(str(_board_lock_path(state.path)), os.O_RDWR | os.O_CREAT, 0o644)
        except OSError:
            fd = None
        if fd is not None:
            try:
                _lock_file(fd, "board", BOARD_LOCK_WAIT_S)
                held = True
            except RoadmapError:
                os.close(fd)
                raise
    try:
        if held:
            _board_header_from_disk(state)
        return _board_start_locked(state, port)
    finally:
        if fd is not None:
            if held:
                _unlock_file(fd)
            os.close(fd)


def _board_start_locked(state: State, port: int | None) -> dict[str, Any]:
    url, pid = board_header(state)  # a recorded value that does not count starts a fresh board
    replaced = False
    if url and board_alive(url, state.slug):
        found = board_build_of(url, state.slug)
        if found is None:  # a slow answer: once more, with time, before giving up on reading it
            found = board_build_of(url, state.slug, timeout=BOARD_BUILD_RETRY_S)
        if found is None or found == board_build():
            # the same build, or one that cannot be read: replacing a current board on a slow answer is the
            # worse mistake, so only a definite other build is replaced
            return {"url": url, "pid": pid, "reused": True, "opened": False}
        if pid is None or not board_alive(url, state.slug, pid=pid):
            # board_stop would not signal it (the server's pid is not the recorded one), and starting another
            # would leave this one running unreferenced: refuse, and leave the header as it is
            raise RoadmapError(
                f"the board at {url} is of another build, but its server pid is not the recorded one "
                f"({state.header['board-pid'] or 'none'}): stop that board yourself, then run board start again"
            )
        replaced = board_stop(state)["stopped"]
        deadline = time.monotonic() + BOARD_STOP_WAIT_S
        while replaced and board_alive(url, state.slug, timeout=0.5) and time.monotonic() < deadline:
            time.sleep(0.1)
    if not BOARD_SCRIPT.is_file():
        raise RoadmapError("roadmap_board.py not found next to roadmap_state.py")
    state_path = Path(state.path).resolve()
    folder = board_dir()
    # home comes as an argument, never as the working folder: no handle in home between polls
    command = [sys.executable, str(BOARD_SCRIPT), "--state", str(state_path), "--root", str(state_path.parents[2]),
               "--board-dir", str(folder)]
    if port is not None:
        command += ["--port", str(port)]
    options: dict[str, Any] = {}
    if sys.platform == "win32":
        # a hidden console, not DETACHED_PROCESS: with no console at all, every git and gh the
        # board runs opens its own visible window
        options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    else:
        options["start_new_session"] = True
    proc = subprocess.Popen(
        command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        encoding="utf-8", errors="replace", cwd=str(folder), **options,
    )
    assert proc.stdout is not None and proc.stderr is not None
    try:
        line = read_startup_line(proc.stdout, BOARD_START_TIMEOUT)
    except RoadmapError as exc:
        # the pipe stays open: after a timeout the reader thread still holds it
        if str(exc) == BOARD_NO_LINE:
            raise RoadmapError(board_no_line(proc)) from exc
        proc.terminate()
        raise
    proc.stdout.close()
    # a running board's later stderr (a failed tick's traceback) goes nowhere, as before
    proc.stderr.close()
    state.header["board-url"] = line["url"]
    state.header["board-pid"] = str(line["pid"])
    append_log(state, f"board started {line['url']}")
    opened, why = False, ""
    if not os.environ.get("ROADMAP_NO_BROWSER"):
        opened, why = open_in_browser(line["url"], opener=webbrowser.open)
    if why:
        append_log(state, f"board did not open in the browser: {why}")
    save_state(state)
    result: dict[str, Any] = {"url": line["url"], "pid": line["pid"], "reused": False, "opened": opened}
    if replaced:
        result["replaced"] = True  # a board of another build was stopped for this one
    return result


def board_stop(state: State) -> dict[str, Any]:
    """SIGTERM the recorded server pid only while the recorded URL answers with this slug and
    that same pid: after a reboot the pid may belong to a stranger, and another board may hold
    the port. Both header keys are always cleared."""
    url, pid = board_header(state)
    stopped = False
    if url and pid is not None and board_alive(url, state.slug, pid=pid):
        try:
            os.kill(pid, signal.SIGTERM)
            stopped = True
        except OSError:
            pass
    state.header["board-url"] = ""
    state.header["board-pid"] = ""
    append_log(state, "board stopped")
    save_state(state)
    return {"stopped": stopped}


BOARD_FREEZE_TIMEOUT_S = 30.0  # the board's last read of the roadmap, its closing message and the file
BOARD_FROZEN_LOG_RE = re.compile(r"^- \d{4}-\d{2}-\d{2} \d{2}:\d{2} board frozen (\S+)$")


def board_frozen_url(state: State) -> str:
    """The address of the Log's last `board frozen <url>` line, when `board_url_ok` takes it; else ""."""
    for line in reversed(state.sections.get("Log", "").splitlines()):
        match = BOARD_FROZEN_LOG_RE.match(line.strip())
        if match:
            return match.group(1) if board_url_ok(match.group(1)) else ""
    return ""


def board_freeze_request(url: str, slug: str, timeout: float = BOARD_FREEZE_TIMEOUT_S) -> dict[str, Any]:
    """`POST <url>api/freeze?slug=<slug>`: the board reads the roadmap once more, refuses unless its state file
    reads `released`, writes the final view to its folder and serves only that from then on. The board's own
    answer `{"frozen": true, "file": ...}`, or `{"frozen": false, "why": ...}` (its refusal, or no answer)."""
    target = (url if url.endswith("/") else url + "/") + "api/freeze?" + urllib.parse.urlencode({"slug": slug})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    request = urllib.request.Request(target, data=b"", method="POST")
    try:
        with opener.open(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        exc.close()
        try:
            data = json.loads(body)
        except ValueError:
            data = None
        why = data.get("why") if isinstance(data, dict) else None
        return {"frozen": False, "why": why if isinstance(why, str) and why else f"the board at {url} answered {exc.code}"}
    except (OSError, ValueError, http.client.HTTPException) as exc:
        return {"frozen": False, "why": f"the board at {url} does not answer: {exc}"}
    try:
        data = json.loads(body)
    except ValueError:
        data = None
    if not isinstance(data, dict) or data.get("frozen") is not True or not isinstance(data.get("file"), str):
        return {"frozen": False, "why": f"the board at {url} gave no frozen view"}
    return {"frozen": True, "file": data["file"]}


def board_freeze(state: State) -> dict[str, Any]:
    """`board freeze`, from home once the status is `released` and before the close removes anything: the recorded
    board writes the final view to `<board folder>/<slug>-frozen.json` and from then on reads that file only
    (`board_freeze_request`). On its answer the header's `board-url` and `board-pid` are cleared and `board frozen
    <url>` is logged, in one save: the closed header names no local server (the Log keeps the line), and `board stop` then
    signals nothing. `{"frozen": true, "url", "file"}`, or `{"frozen": false, "why"}` (the close goes on). A second
    call finds the board by the Log's `board frozen` line, asks it again and changes nothing."""
    url = board_header(state)[0]
    recorded = bool(url)
    if not url:
        url = board_frozen_url(state)
    if not url:
        return {"frozen": False, "why": "no board is recorded in the state file"}
    answer = board_freeze_request(url, state.slug)
    if not answer["frozen"]:
        return answer
    if recorded:
        state.header["board-url"] = ""
        state.header["board-pid"] = ""
        append_log(state, f"board frozen {url}")
        save_state(state)
    return {"frozen": True, "url": url, "file": answer["file"]}


def _root(cwd: Path) -> Path:
    try:
        return gs.repo_root(cwd)
    except gs.GitStateError as exc:
        raise RoadmapError(str(exc)) from exc


# --------------------------------------------------------------------------
# passthroughs: another plugin's script, reached through this one
# --------------------------------------------------------------------------

# a skill document names one command line (this script with --data); a sibling plugin's
# script is never named by path, since only this script knows where that plugin lives
WIKI_SCRIPTS = {"init": "wiki_init.py", "compile": "wiki_compile.py", "find": "wiki_compile.py"}


def gitstate_passthrough(argv: list[str]) -> int:
    """`gitstate <state|release-state|prod-state|...> ...`: roadgit's gitstate CLI, in this process,
    on the remaining arguments. It prints its own JSON and sets the exit code."""
    return int(gs.main(argv) or 0)


def _find_args(argv: list[str], cwd: Path) -> list[str]:
    """`find [--wiki <dir>] <terms>` as wiki_compile.py takes it: `--wiki <dir> find <terms>`.
    Without `--wiki`, the wiki of the repository the command runs in."""
    rest: list[str] = []
    wiki = ""
    items = iter(argv)
    for item in items:
        if item == "--wiki":
            wiki = next(items, "")
        elif item.startswith("--wiki="):
            wiki = item.split("=", 1)[1]
        else:
            rest.append(item)
    if not wiki:
        try:
            root = gs.repo_root(cwd)
        except gs.GitStateError:
            root = cwd
        wiki = (Path(root) / WIKI_DIR).as_posix()
    return ["--wiki", wiki, "find", *rest]


def wiki_passthrough(action: str, argv: list[str], cwd: Path) -> int:
    """`wiki init ...` runs roadwiki's wiki_init.py, `wiki compile ...` its wiki_compile.py, and
    `wiki find <terms>` that script's search; each with this interpreter, printing its own output."""
    script = wiki_script_path(WIKI_SCRIPTS[action])
    if not script.is_file():
        raise RoadmapError(
            f"the roadwiki plugin has no {script.name}. Fix: {update_fix('roadwiki', restart=False)}"
        )
    args = _find_args(argv, cwd) if action == "find" else list(argv)
    return subprocess.call([sys.executable, str(script), *args], cwd=str(cwd))


# --------------------------------------------------------------------------
# the memory command: the user's own memory step, at each wave boundary and at the close
# --------------------------------------------------------------------------

MEMORY_TIMEOUT_S = 300
# the exit codes a shell gives a command it cannot find: sh and bash 127 (126: not executable),
# cmd.exe 9009
MEMORY_NOT_FOUND = (126, 127, 9009)
MEMORY_TAIL_LINES = 3
MEMORY_TAIL_CHARS = 300
TREE_KILL_ROUNDS = 3  # snapshots taken to catch a child started while its parent was being stopped
MEMORY_REAP_S = 10  # seconds for the stopped shell to be reaped


def memory_show() -> dict[str, Any]:
    """The memory command the settings hold and how it runs: `none` (empty), `slash` (a slash
    command the session invokes) or `shell`. Never raises: a settings error comes back as
    `error`, with kind `none`."""
    try:
        command = settings.load_settings()["memory_command"].strip()
    except RoadmapError as exc:
        return {"command": "", "kind": "none", "error": str(exc)}
    kind = "none" if not command else "slash" if command.startswith("/") else "shell"
    return {"command": command, "kind": kind}


# `memory skills` lives in doctor.py: it needs no git, so it answers when roadgit is missing
memory_skills = doctor.memory_skills


def _descendants(snapshot: ProcessSnapshot, roots: set[int]) -> set[int]:
    """Every process the snapshot shows below `roots` (children, their children, ...)."""
    children: dict[int, list[int]] = {}
    for info in snapshot.processes.values():
        children.setdefault(info.ppid, []).append(info.pid)
    found: set[int] = set()
    todo = list(roots)
    while todo:
        for child in children.get(todo.pop(), []):
            if child not in found and child not in roots:
                found.add(child)
                todo.append(child)
    return found


def _kill_tree(pid: int) -> None:
    """Stop `pid` and every process below it. POSIX: the process group `pid` leads (it was
    started in its own session) gets SIGKILL. Both systems: the snapshot's descendants of
    `pid` are stopped with `_kill_process`, and the snapshot is taken again for children a
    dying parent started meanwhile."""
    if sys.platform != "win32":
        try:
            os.killpg(pid, signal.SIGKILL)
        except OSError:
            pass
    stopped: set[int] = set()
    for _ in range(TREE_KILL_ROUNDS):
        snapshot = _process_snapshot(set())
        targets = ({pid} | _descendants(snapshot, stopped | {pid})) if snapshot is not None else {pid}
        targets -= stopped
        if not targets:
            return
        for target in sorted(targets, key=lambda item: item != pid):  # the root first
            _kill_process(target)
        stopped |= targets
        if snapshot is None:
            return


def _memory_where(cwd: Path, slug: str | None) -> tuple[Path, State | None]:
    """Where the command runs and the state file its Log line goes to: home of the open
    roadmap; without one, the repository root, or `cwd` outside any repository."""
    try:
        root = gs.repo_root(cwd)
    except gs.GitStateError:
        return cwd, None
    try:
        state = load_state(root, slug)
    except (RoadmapError, OSError, ValueError):
        return root, None
    home = Path(state.header["home"])
    return (home if home.is_dir() else root), state


def _stderr_tail(raw: bytes) -> str:
    lines = [line.strip() for line in raw.decode("utf-8", errors="replace").splitlines() if line.strip()]
    tail = " / ".join(lines[-MEMORY_TAIL_LINES:])
    return tail[-MEMORY_TAIL_CHARS:] if tail else "no output on stderr"


MEMORY_COMMAND_ENV = "ROADMAP_MEMORY_COMMAND"
# bash reads the command from the environment: a Windows command line cannot carry every
# quote and backslash of a shell command through to bash unchanged
MEMORY_BASH_SCRIPT = f'eval "${MEMORY_COMMAND_ENV}"'


def memory_argv(command: str) -> tuple[Any, bool, dict[str, str] | None]:
    """How the shell-form memory command starts: `(args, shell, env)` for Popen. POSIX:
    `/bin/sh -c` (shell=True), env unchanged (None). Windows: Git Bash's `bash -c`, the POSIX
    shell every other command roadmap prints runs in, with the command in env
    ROADMAP_MEMORY_COMMAND; cmd.exe (shell=True) only when Git Bash is not found."""
    if doctor.platform() == "win32":
        bash = doctor.git_bash()
        if bash:
            return [bash, "-c", MEMORY_BASH_SCRIPT], False, {**os.environ, MEMORY_COMMAND_ENV: command}
    return command, True, None


def _memory_shell(command: str, home: Path, timeout_s: int) -> dict[str, Any]:
    """Run `command` through the shell in `home` (memory_argv), stdin closed, stderr kept in a
    temporary file (a pipe could hold the wait open after a timeout). In its own process group
    (Windows) or session (POSIX), like the board, so `_kill_tree` reaches everything it started."""
    args, shell, env = memory_argv(command)
    options: dict[str, Any] = {}
    if sys.platform == "win32":
        options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    else:
        options["start_new_session"] = True
    with tempfile.TemporaryFile() as err:
        try:
            proc = subprocess.Popen(args, shell=shell, env=env, cwd=str(home), stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=err, **options)
        except OSError as exc:
            return {"status": "failed", "reason": f"could not start it: {exc}"}
        try:
            code = proc.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            _kill_tree(proc.pid)
            try:
                proc.wait(timeout=MEMORY_REAP_S)
            except subprocess.TimeoutExpired:
                proc.kill()
            return {"status": "timeout", "reason": f"no exit after {timeout_s} s; stopped it and its child processes"}
        err.seek(0)
        stderr = err.read()
    if code == 0:
        return {"status": "ok", "reason": None}
    if code in MEMORY_NOT_FOUND or b"is not recognized as an internal or external command" in stderr:
        return {"status": "failed", "reason": "command not found"}
    return {"status": "failed", "reason": f"exit {code}: {_stderr_tail(stderr)}"}


def memory_run(timeout_s: int = MEMORY_TIMEOUT_S, *, cwd: Path | None = None, slug: str | None = None) -> dict[str, Any]:
    """`memory run`: run the memory command when it is a shell command, and say how it went:
    `skipped` (none set, or a slash command, which the session runs), `ok`, `failed` or
    `timeout`. Never raises. A `failed` or `timeout` appends `memory command <status>: <reason>`
    to the open roadmap's Log."""
    where = cwd or Path.cwd()
    try:
        home, state = _memory_where(where, slug)
    except (RoadmapError, gs.GitStateError, OSError, ValueError):
        home, state = where, None
    shown = memory_show()
    if shown.get("error"):
        result: dict[str, Any] = {"status": "failed", "reason": shown["error"]}
    elif shown["kind"] == "none":
        result = {"status": "skipped", "reason": "nothing to run: no memory command is set"}
    elif shown["kind"] == "slash":
        result = {"status": "skipped", "reason": "slash command: the session runs it"}
    else:
        try:
            result = _memory_shell(shown["command"], home, max(1, int(timeout_s)))
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            result = {"status": "failed", "reason": f"{type(exc).__name__}: {exc}"}
    if state is not None and result["status"] in ("failed", "timeout"):
        try:
            append_log(state, f"memory command {result['status']}: {result['reason']}")
            save_state(state)
        except (RoadmapError, OSError, ValueError):
            pass
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="roadmap_state.py", description=__doc__.splitlines()[0])
    common = argparse.ArgumentParser(add_help=False)
    # SUPPRESS: a subparser's own default would overwrite a top-level `--slug demo status`
    common.add_argument("--slug", default=argparse.SUPPRESS, help="roadmap slug when docs/roadmap holds several")
    parser.add_argument("--slug", default=None, help=argparse.SUPPRESS)
    parser.add_argument("--data", default=None, help="roadmap's data folder (the registry); before the subcommand")
    sub = parser.add_subparsers(dest="command", required=True)
    # every subparser below is created with parents=[common], so `status --slug demo` parses too
    init = sub.add_parser("init", help="create the state file from a triage JSON", parents=[common])
    init.add_argument("new_slug", metavar="slug")
    init.add_argument("--home", required=True, help="the checkout that holds the trunk")
    init.add_argument("--from", dest="triage", required=True, help="triage JSON path")
    init.add_argument("--status", choices=("setup", "intake"), default="setup", help="the first status (default setup)")
    setp = sub.add_parser(
        "set", help="set cells: set slice|gate|repo <id> key=value ..., or set header key=value ...", parents=[common]
    )
    setp.add_argument("kind", choices=("slice", "gate", "repo", "header"))
    setp.add_argument("ident", help="slice or gate id, repo name; header takes none (a '-' placeholder is accepted)")
    setp.add_argument("pairs", nargs="*")
    setp.add_argument(
        "--blocked-from", dest="blocked_from", default=None,
        help="set slice: a text file whose text becomes the blocked cell, cleaned; give it last, after the pairs",
    )
    logp = sub.add_parser("log", help="append one Log line: the text, or --from <file>", parents=[common])
    logp.add_argument("text", nargs="?", default=None)
    logp.add_argument("--from", dest="source", default=None, help="a text file whose text is the line, checked as the text is")
    gop = sub.add_parser(
        "go", help="the standing go for one section: on, off, show, took --from <file>, take-cut <id>;"
        " spoken [--end]: a go given in plain words, for this session", parents=[common],
    )
    gop.add_argument("action", choices=("on", "off", "show", "took", "take-cut", "spoken"))
    gop.add_argument("ident", nargs="?", default=None, help="take-cut: the slice id")
    gop.add_argument("--from", dest="source", default=None, help="took: a text file holding the one-line answer")
    gop.add_argument("--end", action="store_true", help="spoken: end the go given in plain words")
    hp = sub.add_parser("handoff", help="parse one plan's handoff block", parents=[common])
    hp.add_argument("plan")
    st = sub.add_parser("status", help="derived status of every slice and gate", parents=[common])
    st.add_argument("--live", default=None, help="comma-separated lead ids alive in this session; an empty string means none alive")
    st.add_argument("--no-gh", action="store_true")
    st.add_argument("--write-map", action="store_true", help="rewrite the Map section (run/done/status bookkeeping only)")
    bf = sub.add_parser("brief", help="the short resume, plain text (not JSON): where the run stands and what to read next",
                        parents=[common])
    bf.add_argument("--live", default=None, help="as status --live: comma-separated lead ids alive in this session; an empty string means none alive")
    bf.add_argument("--no-gh", action="store_true")
    tk = sub.add_parser("tick", help="mark one or several gates done", parents=[common])
    tk.add_argument("gates", nargs="+", metavar="gate", help="gate ids; every id is checked before any is ticked")
    mp = sub.add_parser("map", help="ASCII and Mermaid maps", parents=[common])
    which = mp.add_mutually_exclusive_group()
    which.add_argument("--ascii", action="store_true", help="only the ASCII map")
    which.add_argument("--mermaid", action="store_true", help="only the Mermaid map")
    ru = sub.add_parser("rules", help="rules section of the project CLAUDE.md", parents=[common])
    ru.add_argument("action", choices=("render", "check", "install", "retire"))
    pr = sub.add_parser("probe", help="repo facts for /roadmap:setup", parents=[common])
    pr.add_argument("--todo", default=None, help="todo file to triage (default: TODOS.md at the repo root)")
    sub.add_parser("manifest", help="derive the manifest sections from the handoff blocks", parents=[common])
    pf = sub.add_parser("preflight", help="run preconditions, every check reported", parents=[common])
    pf.add_argument("--fix", choices=("auto", "ask"), help="run the auto (or, after a yes, the ask) fixes, then check again")
    pf.add_argument("--model", default=None,
                    help="the model id of the session that runs the orchestrator: adds the compact window row")
    cw = sub.add_parser("compact-window", help="write the compaction window for one model (preflight's fix)",
                        parents=[common])
    cw.add_argument("action", choices=("write",))
    cw.add_argument("--model", required=True, help="the model id the window is written for")
    rf = sub.add_parser(
        "release-fixes", help="the release probe's refusals /roadmap:done fixes itself, each with its fix", parents=[common],
    )
    rf.add_argument("--fix", choices=("auto", "ask"), help="run the auto (or, after a yes, the ask) fixes, then check again")
    sub.add_parser("dispatch", help="slices to launch now", parents=[common])
    pc = sub.add_parser("pr-check", help="is this slice's PR safe to merge?", parents=[common])
    pc.add_argument("ident")
    bt = sub.add_parser("built", help="under integrate: write `built <id> at <head>` once the PR passes pr-check", parents=[common])
    bt.add_argument("ident")
    rk = sub.add_parser(
        "recheck",
        help="an early plan's re-check: write `stands`, or list the relied-on files the trunk changed (nothing written)",
        parents=[common],
    )
    rk.add_argument("ident")
    rk.add_argument("--verdict", choices=("rechecked", "blocked"), default=None, help="write the re-check agent's verdict")
    rl = sub.add_parser(
        "relaunch", help="restart a slice's lead clock for a cause, or pause the slice (the run's relaunch steps)",
        parents=[common],
    )
    rl.add_argument("ident", help="slice id")
    rl_how = rl.add_mutually_exclusive_group(required=True)
    rl_how.add_argument(
        "--cause", choices=RELAUNCH_CAUSES,
        help="why the lead is replaced; only stalled counts toward relaunches (two at most)",
    )
    rl_how.add_argument(
        "--pause", choices=PAUSE_KINDS,
        help=f"limit: paused for {PAUSE_LIMIT_MIN} minutes on a usage limit; slot: paused until a lead slot is free",
    )
    rl.add_argument(
        "--ended", action="store_true",
        help="--cause session-end: this session's task list shows the lead's task ended",
    )
    lp = sub.add_parser(
        "launched", help="record the Claude Code process that launched a slice's lead (right after its lease)",
        parents=[common],
    )
    lp.add_argument("ident", help="slice id")
    li = sub.add_parser(
        "limit", help="back: this session has just come back from a usage limit (one Log line, read by status)",
        parents=[common],
    )
    li.add_argument("action", choices=("back",))
    mk = sub.add_parser(
        "mark", help="record a step done once that a re-entry must not repeat (one Log line, read by status)",
        parents=[common],
    )
    mk.add_argument("name", help="one of %s (N a wave number)" % ", ".join(MARK_NAMES))
    mk.add_argument("--value", default=None, help="what the step left (a commit, a path, a result); default done")
    cc = sub.add_parser(
        "cut-check", help="is a slice's cut complete? merge in progress, branches left, markers, dirty tree (read-only)",
        parents=[common],
    )
    cc.add_argument("ident", help="slice id")
    cu = sub.add_parser("cut", help="the one writer of a branch cut's state (its `blocked` text, its base-sha)", parents=[common])
    cu.add_argument("ident", help="slice id")
    cu_how = cu.add_mutually_exclusive_group(required=True)
    cu_how.add_argument("--resolving", metavar="BRANCH", help="a cut agent works on the merge of BRANCH; returns its start number")
    cu_how.add_argument("--question-from", dest="question_from", metavar="REPORT", help="write the owner's question from a blocked cut report file")
    cu_how.add_argument("--answer-from", dest="answer_from", metavar="FILE", help="store the owner's answer to the cut question, one line, before it is applied")
    cu_how.add_argument("--no-report", dest="no_report", metavar="BRANCH", help="the agent gave no usable report twice: ask the owner to let it try once more")
    cu_how.add_argument("--clear", action="store_true", help="empty a cut text (any other block is refused)")
    cu_how.add_argument("--done", action="store_true", help="move base-sha to the head once the cut is complete, and empty a cut text")
    cu_how.add_argument("--stop", action="store_true", help="cut-check is not ok for a reason no agent can fix: block the slice for the owner")
    cu.add_argument(
        "--after-limit", dest="after_limit", action="store_true",
        help="--resolving: a start after a usage limit, not counted (implied when cut-<id> last ended limit)",
    )
    cu.add_argument("--report-from", dest="report_from", metavar="REPORT", help="--clear: a cut report file whose `resolved` goes into the Log line")
    ag = sub.add_parser("agent", help="the agent record: start, end, hold the watch (busy), give a silent agent more time (extend), or ask before a kill (check)", parents=[common])
    ag.add_argument("action", choices=("start", "end", "busy", "extend", "check"))
    ag.add_argument("name", help="the agent's name: plan-<id>, integrator-w<N>, librarian-w<N>, cut-<id> or mf-<id> (extend, check: lead-<id> too)")
    ag.add_argument("--role", choices=AGENT_ROLES, help="start: the agent's role")
    ag.add_argument("--subject", help="start: the slice id (a wave number for the integrator and the librarian)")
    ag.add_argument("--cause", choices=AGENT_CAUSES, help="start: why this is a restart (limit is not counted)")
    ag.add_argument("--outcome", choices=AGENT_OUTCOMES, help="end: how the agent ended")
    ag.add_argument("--from", dest="source", default=None, help="end: the agent's own report file; its concerns go into the line")
    ag.add_argument("--attempt", type=int, default=None, help="end: the attempt it closes (the current one by default)")
    ag.add_argument("--for", dest="minutes", default=None, help="busy: whole minutes to hold, 1 to 120; extend: more minutes, 60 at most count")
    w = sub.add_parser("watch", help="watchdog: one stdout line per event, for the Monitor tool", parents=[common])
    w.add_argument("--interval", type=int, default=60, help="seconds between polls")
    w.add_argument("--once", action="store_true", help="poll once and exit")
    w.add_argument("--reset", action="store_true", help="forget every stage, print time and signature (run start)")
    w.add_argument("--forget", default="", help="comma-separated slice ids to forget (a relaunch)")
    w.add_argument("--gh", action="store_true", help="ask gh each poll so an orphaned lead's PR is seen (resume)")
    ko = sub.add_parser("kickoff", help="render a kickoff prompt", parents=[common])
    ko.add_argument("kind", choices=KICKOFF_KINDS)
    ko.add_argument(
        "ident", nargs="?",
        help="slice id (lead, merge-forward, planner, cut); integrator and librarian take none",
    )
    ko.add_argument("--problem-from", dest="problem_from", default=None, help="integrator, cut: text file holding the problem")
    ko_to = ko.add_mutually_exclusive_group()
    ko_to.add_argument("--out", help="also write the text to this file, byte for byte (headless leads read it from stdin)")
    ko_to.add_argument(
        "--prompt-to", dest="prompt_to", default=None, metavar="FILE",
        help="write the text to this file, byte for byte, and print instead of it the one-line prompt that names the file",
    )
    rf = sub.add_parser("runfiles", help="this roadmap's hand-off folder: create it and print it, or remove it",
                        parents=[common])
    rf.add_argument("--clear", action="store_true", help="remove the folder (the close, /roadmap:done)")
    rp = sub.add_parser("report", help="parse a subagent's closing report saved to a file", parents=[common])
    rp.add_argument("file")
    rp.add_argument("--kind", choices=tuple(REPORT_SPECS), default="lead", help="which report block (default lead)")
    lc = sub.add_parser("look-at-check", help="a lead checks its own report file: one look-at line per gate, each link real",
                        parents=[common])
    lc.add_argument("file")
    lc.add_argument("gates", nargs="*", help="the gate ids the kickoff names")
    cx = sub.add_parser("context", help="get, set or answer one slice's Context block", parents=[common])
    cx.add_argument("action", choices=("get", "set", "answer"))
    cx.add_argument("ident", help="slice id")
    cx.add_argument("--from", dest="source", default=None, help="text file: the block (set) or one answer per line (answer)")
    cx.add_argument("--sit-in", action="store_true", help="answer: mark the slice for a sit-in discussion")
    wv = sub.add_parser("waves", help="derive every slice's wave from plan-after", parents=[common])
    wv.add_argument("action", choices=("derive",))
    sc = sub.add_parser("screens", help="each repo slice's settled scope and open questions", parents=[common])
    sc.add_argument("--text", action="store_true", help="also return the screens as text")
    sc.add_argument("--id", dest="ident", default=None, help="only this slice")
    td = sub.add_parser(
        "todo", help="add the triage's slices to TODOS.md, tick one slice's lines, or sync the follow-up and later"
        " sections", parents=[common],
    )
    td.add_argument("action", choices=("add", "tick", "sync"))
    td.add_argument("ident", nargs="?", default=None, help="slice id (tick)")
    td.add_argument("--from", dest="source", default=None, help="triage JSON path (add)")
    td.add_argument("--later-from", dest="later_from", default=None,
                    help="sync: the left-over items, one per line, `<slice id or run>: <text>`")
    cl = sub.add_parser(
        "close", help="facts --from <file>: the tail's tests, review points and reason for the closing messages",
        parents=[common],
    )
    cl.add_argument("action", choices=("facts",))
    cl.add_argument("--from", dest="source", required=True,
                    help="lines `tests: <text>` (one), `review: <text>` (5 at most), `reason: <text>` (one)")
    tl = sub.add_parser("tail", help="paths: the tail's closing commit, only the paths that exist", parents=[common])
    tl.add_argument("action", choices=("paths",))
    tl.add_argument("--note", default=None, help="the raw note tail step 4 wrote, if any")
    sub.add_parser("collisions", help="rename slices whose feature branch already exists", parents=[common])
    gt = sub.add_parser(
        "gates", help="auto-tick: tick open slice gates whose env key is in .env; ready: announce newly ready gates;"
        " later <id>: move an open advisory gate after the release",
        parents=[common],
    )
    gt.add_argument("action", choices=("auto-tick", "ready", "later"),
                    help="auto-tick, ready: announce gates that just became ready, or later: move one gate after the release")
    gt.add_argument("ident", nargs="?", default=None, help="gate id (later)")
    pk = sub.add_parser("plan-check", help="did the planner leave a spec and a valid plan?", parents=[common])
    pk.add_argument("ident", help="slice id")
    bl = sub.add_parser("baseline", help="capture the trunk's known failures, or compare a run against them", parents=[common])
    bl.add_argument("action", choices=("capture", "compare", "reuse"))
    bl.set_defaults(baseline_parser=bl)
    bl.add_argument("--from", dest="source", default=None, help="capture, compare: a test run's output saved to a file (required there)")
    bl.add_argument("--record", action="store_true", help="compare: list the known failures in the Flaky section")
    bl.add_argument("--exit", dest="exit_code", type=int, default=None,
                    help="the check command's exit status; 126, 127 or 9009 (could not start) records nothing")
    ig = sub.add_parser("integrate", help="integration branch, worktree and merge order, the cut tips that carry a slice, or record its PR", parents=[common])
    ig.add_argument("action", choices=("order", "carried", "record", "step", "steps", "tip", "probe", "problem"))
    ig.add_argument("ident", nargs="?", default=None, help="carried: the slice id; step: the wave number")
    ig.add_argument("more", nargs="*", help="step: the kind (%s), then the slice id" % ", ".join(INTEGRATE_STEP_KINDS))
    ig.add_argument("--via", default=None, help="step merged: the slice whose cut carried it")
    ig.add_argument("--pr", type=int, default=None, help="record: the merged integration PR's number; step opened: the opened one's")
    ig.add_argument("--from", dest="source", default=None, help="tip, probe: a test run's output saved to a file")
    ig.add_argument("--exit", dest="exit_code", type=int, default=None,
                    help="tip, probe: the check command's exit status; 126, 127 or 9009 (could not start) records nothing")
    ig.add_argument("--at", default=None, help="probe: the full id of the commit the search asked for (`probe_at`)")
    ig.add_argument("--to", default=None, help="problem: the file to write the integrator's problem to")
    rps = sub.add_parser("repos", help="add, list or find the other repositories slices work in", parents=[common])
    rps.add_argument("action", choices=("add", "list", "find"))
    rps.add_argument("name", nargs="?", default=None, help="repository name (add, find)")
    rps.add_argument("--path", default=None, help="add: the repository's main checkout")
    wr = sub.add_parser("worktrees", help="remove the merged worktrees the state file names", parents=[common])
    wr.add_argument("action", choices=("remove",))
    mk = sub.add_parser("marker", help="write, clear or show the repository's roadmap marker", parents=[common])
    mk.add_argument("action", choices=("write", "clear", "show"))
    sub.add_parser("locate", help="find this repository's roadmap and its home from any checkout", parents=[common])
    to = sub.add_parser("takeover", help="make this installation the owner of a roadmap, from its new home on the trunk",
                        parents=[common])
    to.add_argument("target", metavar="slug", help="the roadmap to take over")
    to.add_argument("--created-home", dest="created_home", action="store_true",
                    help="home was created for this takeover (home-created=yes)")
    tk = sub.add_parser("trunk", help="push the trunk from home, replaying onto origin's trunk when it moved",
                        parents=[common])
    tk.add_argument("action", choices=("push",))
    tm = sub.add_parser("teammates", help="the roadmaps on origin that another installation owns", parents=[common])
    tm.add_argument("--fetch", action="store_true", help="git fetch origin first; a failed fetch reads the refs already here")
    sub.add_parser("next", help="the recovery brief: where it stands, what to do, what to type and where",
                   parents=[common])
    yo = sub.add_parser("you", help="render or delete the user's instruction file docs/roadmap/<slug>.you.md", parents=[common])
    yo.add_argument("action", choices=("render", "delete"))
    sa = sub.add_parser("slices", help="add slices and gates to the cut (status intake)", parents=[common])
    sa.add_argument("action", choices=("add",))
    sa.add_argument("--from", dest="source", required=True, help='triage JSON: {"slices": [...], "gates": [...]}')
    tn = sub.add_parser("tune", help="add a tune round's slices (status merged or tuning)", parents=[common])
    tn.add_argument("action", choices=("add",))
    tn.add_argument("--from", dest="source", required=True, help='JSON file: {"slices": [{"id": "t1-...", ...}]}')
    cr = sub.add_parser("codex", help="write a slice's Codex review prompt, or run the review", parents=[common])
    cr.add_argument("action", choices=("prompt", "run"))
    cr.add_argument("ident", help="slice id")
    cr.add_argument("--out", required=True, help="prompt: the prompt file; run: the result file (prompt beside it)")
    cr.add_argument("--timeout-min", dest="timeout_min", type=float, default=15.0, help="run: give up after N minutes")
    cr.add_argument("--again", action="store_true", help="run: start a new attempt, whatever the record says")
    bd = sub.add_parser("board", help="start, stop or freeze the roadmap board, or check it on a throwaway roadmap",
                        parents=[common])
    bd.add_argument("action", choices=("start", "stop", "freeze", "selftest"))
    bd.add_argument("--port", type=int, default=None, help="start: the port to ask the board for")
    mo = sub.add_parser("models", help="the model and agent type each kind of agent is started on",
                        parents=[common])
    mo.add_argument("action", choices=("show", "set", "machine"),
                    help="show: the models; set: this roadmap's tiers; machine: back to the machine's settings")
    mo.add_argument("--machine", action="store_true", help="show: the machine's settings, whatever the folder")
    mo.add_argument("--top", default=None, help="the tier for judgement work (top, second, third, inherit)")
    mo.add_argument("--builder", default=None, help="the tier for building (second, third, inherit)")
    me = sub.add_parser("memory", help="show or run the user's memory command, or find skills to offer as one",
                        parents=[common])
    me.add_argument("action", choices=("show", "run", "skills"))
    me.add_argument("--timeout", type=int, default=MEMORY_TIMEOUT_S, help="run: seconds before it is stopped")
    gp = sub.add_parser("gitstate", help="run the roadgit plugin's gitstate: gitstate <state|release-state|prod-state|...>")
    gp.add_argument("args", nargs=argparse.REMAINDER, help="gitstate's subcommand and its options")
    wk = sub.add_parser("wiki", help="run a roadwiki script: wiki init|compile|find ...")
    wk.add_argument("action", choices=tuple(WIKI_SCRIPTS))
    wk.add_argument("args", nargs=argparse.REMAINDER, help="the script's own arguments")
    doctor.add_commands(sub, common)
    return parser


def _dispatch(args: argparse.Namespace, cwd: Path) -> dict[str, Any]:
    if args.command == "handoff":  # needs no state file and no repo
        plan = Path(args.plan)
        return parse_handoff((plan if plan.is_absolute() else cwd / plan).read_text(encoding="utf-8"), args.plan)
    if args.command == "report":  # needs no state file and no repo
        report = Path(args.file)
        text = (report if report.is_absolute() else cwd / report).read_text(encoding="utf-8")
        parsed = parse_report(follow_report_pointer(text, lambda: _runfiles_of(cwd, args.slug)), args.kind)
        record_report(cwd, args.kind, parsed, args.slug)  # from home only; elsewhere a pure parse
        return parsed
    if args.command == "look-at-check":  # read-only, from the lead's worktree; needs no state file
        report = Path(args.file)
        return look_at_check(
            (report if report.is_absolute() else cwd / report).read_text(encoding="utf-8-sig"), args.gates, cwd,
        )
    if args.command == "locate":  # from any checkout; home need not exist
        return locate_roadmap(cwd, args.slug)
    if args.command == "next":  # from any checkout, or outside git; reads only
        return next_brief(cwd, args.slug)
    if args.command == "models" and args.action == "show":  # no claude process; reads a state file if one is open
        return models_show_for(cwd, args.slug, args.machine, args.top, args.builder)
    if args.command == "memory":  # never fails: a broken command is reported in the payload
        if args.action == "show":
            return memory_show()
        if args.action == "skills":
            return memory_skills()
        return memory_run(args.timeout, cwd=cwd, slug=args.slug)
    if args.command in NO_GITSTATE:  # doctor, plugins, settings show|set: no repo, no state file
        return doctor.dispatch(args, cwd)
    if args.command == "board" and args.action == "selftest":  # a throwaway roadmap, no repo needed
        if args.port is not None:
            raise RoadmapError("--port goes with board start")
        return doctor.board_selftest()
    if args.command in ("preflight", "compact-window") and args.model is not None:
        check_model_id(args.model)
    root = _root(cwd)
    if args.command == "compact-window":  # preflight's fix, run in home; needs no state file
        return compact_window_write(root, args.model)
    if args.command == "init":
        path = root / STATE_DIR / f"{args.new_slug}.md"
        if path.exists():
            if _closed_old_format(path):  # skipped by the probe, so intake may have picked its slug
                raise RoadmapError(
                    f"{path} already exists: a closed roadmap an older roadmap version wrote. Fix: choose"
                    f" another slug, or move that file out of {STATE_DIR}."
                )
            raise RoadmapError(f"{path} already exists")
        triage = json.loads(Path(args.triage).read_text(encoding="utf-8"))
        refuse_teammates_ids(root, [str(item.get("id", "")) for item in triage.get("slices", [])])
        state = init_state(args.new_slug, Path(args.home), triage, status=args.status, root=root)
        state.path = path
        save_state(state)
        track_roadmap(state, root)
        you_write(state, root)
        return {"path": path.as_posix(), "slices": len(state.slices), "gates": len(state.gates)}
    if args.command == "marker" and args.action in ("clear", "show"):  # need no state file
        if args.action == "clear":
            try:
                slug: str | None = load_state(root, args.slug).slug
            except NotOwnerError:  # a teammate's roadmap: its marker is not this clone's to clear
                raise
            except (RoadmapError, OSError, ValueError):
                slug = None
            marker_clear(root, slug)
        return {"marker": marker_read(root)}
    if args.command == "takeover":  # a roadmap this installation does not own yet: no load_state
        return takeover(root, args.target, args.created_home)
    if args.command == "teammates":  # reads origin's refs only; needs no state file of this installation
        return teammate_roadmaps(root, fetch=args.fetch)
    if args.command == "probe":  # runs before any state file exists
        todo = Path(args.todo) if args.todo else None
        return gather_probe(root, todo if todo is None or todo.is_absolute() else cwd / todo)
    if args.command == "repos" and args.action in ("add", "find") and not args.name:
        raise RoadmapError(f"repos {args.action} needs a repository name")
    if args.command == "repos" and args.action == "find":  # runs before any state file exists
        return {"candidates": [path.as_posix() for path in find_repo_candidates(args.name, main_checkout(root))]}
    if args.command == "agent" and args.action == "busy":  # from any checkout of any repository: the home comes from the slug
        if args.role or args.subject or args.cause or args.outcome or args.source or args.attempt is not None:
            raise RoadmapError("agent busy takes only --for and --slug")
        if args.minutes is None or not args.slug:
            raise RoadmapError("agent busy needs --for <minutes> and --slug <slug>")
        return agent_busy(cwd, args.name, args.minutes, args.slug)
    state = load_state(root, args.slug)
    if args.command == "agent":
        if args.action == "check":  # writes no state file
            if (args.role or args.subject or args.cause or args.outcome or args.source or args.attempt is not None
                    or args.minutes is not None):
                raise RoadmapError("agent check takes no option")
            require_home(state, root)
            return agent_check(state, args.name)
        if args.action == "extend":  # writes no state file
            if args.role or args.subject or args.cause or args.outcome or args.source or args.attempt is not None:
                raise RoadmapError("agent extend takes only --for")
            if args.minutes is None or not (args.minutes.isascii() and args.minutes.isdigit()):
                raise RoadmapError(f"agent extend needs --for <a whole number of minutes>, not {args.minutes!r}")
            require_home(state, root)
            return agent_extend(state, args.name, int(args.minutes), "reply")
        if args.minutes is not None:
            raise RoadmapError("--for goes with agent busy and agent extend")
        require_home(state, root)
        if args.action == "start":
            if args.outcome or args.source or args.attempt is not None:
                raise RoadmapError("--outcome, --from and --attempt go with agent end")
            if not args.role or args.subject is None:
                raise RoadmapError("agent start needs --role and --subject")
            result = agent_start(state, args.role, args.subject, name=args.name, cause=args.cause)
        else:
            if args.role or args.subject or args.cause:
                raise RoadmapError("--role, --subject and --cause go with agent start")
            if not args.outcome:
                raise RoadmapError("agent end needs --outcome")
            text = None
            if args.source and args.outcome == "limit":
                raise RoadmapError(AGENT_LIMIT_FROM_REFUSAL)
            if args.source:
                source = Path(args.source)
                text = (source if source.is_absolute() else cwd / source).read_text(encoding="utf-8-sig")
                text = follow_report_pointer(text, lambda: roadmap_runfiles(state, root))
            result = agent_end(state, args.name, args.outcome, text, attempt=args.attempt)
        save_state(state)
        return result
    if args.command == "repos":
        if args.action == "list":
            return {"repos": state.repos}
        require_home(state, root)
        if not args.path:
            raise RoadmapError("repos add needs --path <the repository's main checkout>")
        path = Path(args.path)
        payload = add_repo(state, args.name, path if path.is_absolute() else cwd / path)
        save_state(state)
        return payload
    if args.command == "status":
        live = split_list(args.live) if args.live is not None else None
        payload = gather_status(root, args.slug, live, use_gh=not args.no_gh)
        if args.write_map and payload["home_ok"]:
            before = state.sections.get("Map", "")
            write_map_section(state, payload)
            if state.sections["Map"] != before:
                save_state(state)
            payload["map_written"] = state.sections["Map"] != before
        return payload
    if args.command == "map":
        payload = gather_status(root, args.slug, None, use_gh=True)
        maps: dict[str, Any] = {}
        if not args.mermaid:
            maps["ascii"] = payload["map_ascii"]
        if not args.ascii:
            maps["mermaid"] = render_mermaid_map(payload)
        return maps
    if args.command == "tick":
        require_home(state, root)
        rows = [gate_row(state, gate_id) for gate_id in dict.fromkeys(args.gates)]  # all valid, or none ticked
        merged = local_merged_ids(state, root)
        readiness = gate_states(state, merged)
        for row in rows:
            row["ticked"] = "yes"
            # allowed: the user may know better than the merge it waited for; the Log says so
            ready, waits_for = readiness[row["id"]]
            early = f" before it was ready (waits for {waits_for})" if ready == "waiting" else ""
            append_log(state, f"gate {row['id']} ticked{early}")
        save_state(state)
        you_write(state, root, merged)
        return {"ticked": [row["id"] for row in rows]}
    if args.command == "set":
        require_home(state, root)
        if args.kind == "header" and "=" in args.ident:  # `set header k=v ...`: no id, first pair kept
            args.ident, args.pairs = "-", [args.ident, *args.pairs]
        if args.blocked_from is not None:  # the same path as `blocked=<text>`, the text read from a file
            if args.kind != "slice":
                raise RoadmapError("set: --blocked-from goes with set slice <id>")
            if any(pair.startswith("blocked=") for pair in args.pairs):
                raise RoadmapError(f"set slice {args.ident}: give blocked= or --blocked-from, not both")
            text = clean_agent_text(read_from_file(cwd, args.blocked_from, f"set slice {args.ident} --blocked-from"))
            args.pairs = [*args.pairs, f"blocked={text}"]
        if not args.pairs:
            raise RoadmapError(f"set {args.kind} {args.ident}: no key=value given")
        apply_set(state, args.kind, args.ident, args.pairs)
        append_log(state, f"set {args.kind} {args.ident} {' '.join(args.pairs)}")
        save_state(state)
        status_set = args.kind == "header" and any(pair.startswith("status=") for pair in args.pairs)
        if status_set:
            track_roadmap(state, root)
        blocked_set = args.kind == "slice" and any(pair.startswith("blocked=") for pair in args.pairs)
        if status_set or blocked_set or args.kind == "gate":
            you_write(state, root)
        return {"path": state.path.as_posix(), "ok": True}
    if args.command == "marker":  # write: from the state file
        require_home(state, root)
        track_roadmap(state, root)
        return {"marker": marker_read(root)}
    if args.command == "you":
        require_home(state, root)
        if args.action == "delete":
            return {"deleted": you_delete(root, state.slug)}
        path = you_write(state, root)
        if not path.is_file():  # released and deleted: nothing written, nothing waits
            return {"path": path.resolve().as_posix(), "open": 0, "done": 0}
        open_count = sum(1 for g in state.gates if g["ticked"] != "yes" and g["owner"] == "user")
        done_count = sum(1 for g in state.gates if g["ticked"] == "yes")
        return {"path": path.resolve().as_posix(), "open": open_count, "done": done_count}
    if args.command == "slices":
        require_home(state, root)
        source = Path(args.source)
        data = json.loads((source if source.is_absolute() else cwd / source).read_text(encoding="utf-8-sig"))
        result = slices_add(state, data)
        save_state(state)
        you_write(state, root)
        return result
    if args.command == "tune":
        require_home(state, root)
        source = Path(args.source)
        data = json.loads((source if source.is_absolute() else cwd / source).read_text(encoding="utf-8-sig"))
        payload = gather_status(root, args.slug, None, use_gh=True)
        statuses = {item["id"]: item["status"] for item in payload["slices"]}
        result = tune_add(state, data.get("slices", []), statuses, data.get("gates", []))
        save_state(state)
        track_roadmap(state, root)
        you_write(state, root, {sid for sid, s in statuses.items() if s == "merged"})
        return result
    if args.command == "log":
        require_home(state, root)
        if (args.text is None) == (args.source is None):
            raise RoadmapError("log: give the text or --from <file>, one of them")
        text = args.text if args.source is None else clean_agent_text(read_from_file(cwd, args.source, "log --from"))
        append_log(state, check_log_text(text))
        save_state(state)
        return {"path": state.path.as_posix(), "ok": True}
    if args.command == "close":  # facts: from home, one Log line that replaces every set before it
        require_home(state, root)
        result = close_facts_record(state, parse_close_facts(read_from_file(cwd, args.source, "close facts --from")))
        save_state(state)
        return result
    if args.command == "models":  # set | machine: from home, one Log line
        if args.machine:
            raise RoadmapError("--machine goes with models show")
        require_home(state, root)
        if state.header["status"] == "released":
            raise RoadmapError("the roadmap is released; there is nothing to change")
        if args.action == "set":
            result = models_set(state, args.top, args.builder)
        else:
            if args.top is not None or args.builder is not None:
                raise RoadmapError("models machine takes no tiers")
            result = models_machine(state)
        save_state(state)
        return result
    if args.command == "go":
        if args.end and args.action != "spoken":
            raise RoadmapError("go: --end goes with spoken")
        if args.action == "show":
            return go_show(state)
        require_home(state, root)
        if args.action == "spoken":
            result = go_spoken(state, end=args.end)
            if result["logged"]:
                save_state(state)
            return result
        if args.action == "take-cut":
            if not args.ident:
                raise RoadmapError("go take-cut needs a slice id")
            result = go_take_cut(state, args.ident)
            if result.get("logged"):
                save_state(state)
            return result
        if args.action == "took":
            if not args.source:
                raise RoadmapError("go took needs --from <file>")
            source = Path(args.source)
            result = go_record(state, (source if source.is_absolute() else cwd / source).read_text(encoding="utf-8-sig"))
        else:
            result = go_on(state) if args.action == "on" else go_off(state)
        save_state(state)
        return result
    if args.command == "trunk":  # push: from home; replays onto origin's trunk when another machine pushed first
        require_home(state, root)
        main_branch = gs.detect_main_branch(root)
        trunk = gs.detect_trunk(root, main_branch)["trunk"] or main_branch
        if not trunk:
            raise RoadmapError(f"no trunk found in home ({root.as_posix()}): git config roadmap.trunk <trunk>")
        return trunk_push(root, trunk, state.slug)
    if args.command == "rules":  # render/check need no home; install/retire write, so they do
        claude_md = root / RULES_FILE
        text, newline = _read_claude_md(claude_md)
        slug, home = state.slug, state.header["home"]
        if args.action == "render":
            return {"section": rules_render(slug, home)}
        if args.action == "check":
            return rules_check(text, slug, home)
        require_home(state, root)
        new_text = rules_install(text, slug, home) if args.action == "install" else rules_retire(text, slug)
        _write_text(claude_md, new_text, newline)
        append_log(state, f"rules {args.action}")
        save_state(state)
        return {"path": claude_md.as_posix(), "action": args.action}
    if args.command == "manifest":
        require_home(state, root)
        main_branch = gs.detect_main_branch(root) or "main"
        trunk = gs.detect_trunk(root, main_branch)["trunk"] or "the trunk"
        owner = {"name": _main_repo_name(root), "trunk": trunk, "main_branch": main_branch}
        payload = build_manifest(state, load_handoffs(state, root), owner, wiki_facts(root)["present"])
        save_state(state)
        you_write(state, root)
        return payload
    if args.command == "preflight" and args.fix:
        require_home(state, root)
        report = preflight(root, state, gather_status(root, args.slug, None, use_gh=True), args.model)
        result = apply_fixes(report, args.fix)
        _log_fixes(root, state.slug, "preflight", result["fixed"])
        again = preflight(root, load_state(root, state.slug), gather_status(root, args.slug, None, use_gh=True), args.model)
        return {**again, **result}
    if args.command == "release-fixes":
        require_home(state, root)
        report = release_fixes(root, state.slug)
        if not args.fix:
            return report
        # not logged: a Log line would dirty home, and the release probe refuses a dirty home;
        # /roadmap:done prints the one line per fix instead
        result = apply_fixes(report, args.fix)
        return {**release_fixes(root, state.slug), **result}
    if args.command in ("preflight", "dispatch"):
        require_home(state, root)
        payload = gather_status(root, args.slug, None, use_gh=True)
        return preflight(root, state, payload, args.model) if args.command == "preflight" else next_dispatch(state, payload, root)
    if args.command == "relaunch":
        require_home(state, root)
        return relaunch(state, root, args.ident, cause=args.cause, pause=args.pause, ended=args.ended)
    if args.command == "launched":
        require_home(state, root)
        return launched(state, args.ident)
    if args.command == "limit":
        require_home(state, root)
        result = limit_back(state)
        save_state(state)
        return result
    if args.command == "mark":
        require_home(state, root)
        result = mark(state, args.name, args.value)
        save_state(state)
        return result
    if args.command == "cut-check":  # read-only, judged in the slice's worktree
        return cut_check(state, root, args.ident)
    if args.command == "cut":
        require_home(state, root)
        if args.after_limit and not args.resolving:
            raise RoadmapError("--after-limit goes with --resolving")
        if args.report_from and not args.clear:
            raise RoadmapError("--report-from goes with --clear")

        def report_file(name: str) -> str:
            source = Path(name)
            return (source if source.is_absolute() else cwd / source).read_text(encoding="utf-8-sig")

        def cut_report_file(name: str) -> str:
            return follow_report_pointer(report_file(name), lambda: roadmap_runfiles(state, root))

        if args.resolving:
            result = cut_resolving(state, args.ident, args.resolving, after_limit=args.after_limit)
        elif args.question_from:
            result = cut_question(state, args.ident, cut_report_file(args.question_from))
        elif args.answer_from:
            result = cut_answer(state, args.ident, report_file(args.answer_from))
            save_state(state)
        elif args.no_report:
            result = cut_no_report(state, args.ident, args.no_report)
        elif args.clear:
            result = cut_clear(state, args.ident, cut_report_file(args.report_from) if args.report_from else None)
        elif args.stop:
            result = cut_stop(state, root, args.ident)
        else:
            result = cut_done(state, root, args.ident)
        you_write(state, root)  # a cut question is a `Do now` entry in the user's file, and leaves it with the cut text
        return result
    if args.command == "pr-check":  # read-only; runs in the slice's repository, against its trunk
        run_root, trunk, _ = slice_root(state, root, args.ident)
        if not run_root.is_dir():
            raise RoadmapError(f"slice {args.ident}: home {run_root.as_posix()} is missing")
        return pr_check(state, run_root, args.ident, trunk)
    if args.command == "built":  # from home, under integrate: writes one Log line, only after pr-check says ok
        require_home(state, root)
        run_root, trunk, _ = slice_root(state, root, args.ident)
        if not run_root.is_dir():
            raise RoadmapError(f"slice {args.ident}: home {run_root.as_posix()} is missing")
        result = built(state, run_root, args.ident, trunk)
        save_state(state)
        return result
    if args.command == "recheck":  # from home: one Log line (`stands`, or the given verdict), nothing when files changed
        require_home(state, root)
        return recheck(state, root, args.ident, args.verdict)
    if args.command == "kickoff":  # read-only, except the --out or --prompt-to file, the hand-off folder, and `planner` of a later wave (one `early plan` Log line)
        trunk = gs.detect_trunk(root, gs.detect_main_branch(root))["trunk"] or "main"
        handoffs = load_handoffs(state, root) if args.kind in ("lead", "merge-forward") else {}
        status_payload = gather_status(root, args.slug, None, use_gh=False) if args.kind == "next" else None
        next_cmd = status_payload["next_command"] if status_payload else ""
        if args.kind == "planner" and args.ident and early_plan_facts(state, root, args.ident) is not None:
            require_home(state, root)  # a later wave's planner writes the read line: from home only
        problem = ""
        if args.problem_from:
            source = Path(args.problem_from)
            problem = (source if source.is_absolute() else cwd / source).read_text(encoding="utf-8-sig")
        text = render_kickoff(
            args.kind, state, root, args.ident, handoffs, trunk, next_cmd,
            today=(planner_day(state, args.ident) if args.kind == "planner" and args.ident else None) or date.today(),
            problem=problem,
            payload=status_payload,
        )
        result: dict[str, Any]
        if args.prompt_to:
            target = Path(args.prompt_to)
            target = (target if target.is_absolute() else cwd / target).resolve()
            target.parent.mkdir(parents=True, exist_ok=True)
            _write_text(target, text, "\n")
            result = {"kind": args.kind, "prompt": KICKOFF_PROMPT.format(path=target.as_posix()), "prompt_to": target.as_posix()}
        else:
            if args.out:
                out = Path(args.out)
                _write_text(out if out.is_absolute() else cwd / out, text, "\n")
            result = {"kind": args.kind, "text": text, "out": args.out}
        if status_payload is not None:  # next: which message it printed (1, 2, 3; 0 for the other statuses)
            result["message"] = next_message(state, root, status_payload)
        facts = early_plan_facts(state, root, args.ident) if args.kind == "planner" and args.ident else None
        if facts is not None:  # a later wave's planner: the heads it read, written once the render is out
            append_log(state, early_plan_log_line(args.ident, facts))
            save_state(state)
        return result
    if args.command == "runfiles":  # the folder lives under the data folder, never in a repository
        folder = roadmap_runfiles(state, root)
        if args.clear:
            return {"dir": folder.as_posix(), "removed": runfiles_clear(data_dir(), folder)}
        folder.mkdir(parents=True, exist_ok=True)
        return {"dir": folder.as_posix()}
    if args.command == "context":  # get is read-only; set and answer write, so they need home
        slice_row(state, args.ident)
        if args.action == "get":
            body = state.context.get(args.ident, "")
            return {"id": args.ident, "body": body, **parse_context_block(body)}
        require_home(state, root)
        if args.sit_in and args.action != "answer":
            raise RoadmapError("--sit-in goes with context answer")
        if not args.source:
            raise RoadmapError(f"context {args.action} needs --from <file>")
        source = Path(args.source)
        text = (source if source.is_absolute() else cwd / source).read_text(encoding="utf-8-sig")
        if args.action == "set":
            body = check_context(_context_text(text))
            if body:
                state.context[args.ident] = body
            else:
                state.context.pop(args.ident, None)
            append_log(state, f"context {args.ident} set")
        else:
            body = context_answer(state.context.get(args.ident, ""), text, args.sit_in)
            state.context[args.ident] = body
            append_log(state, f"context {args.ident} answered")
        save_state(state)
        return {"path": state.path.as_posix(), "id": args.ident, "body": body}
    if args.command == "waves":
        require_home(state, root)
        if state.header["status"] in ("running", "merged", "tuning", "released"):
            raise RoadmapError(f"status is {state.header['status']}: waves are fixed once run starts")
        waves = derive_waves(state)
        append_log(state, "waves derived: " + ", ".join(f"{sid}={n}" for sid, n in waves.items()))
        save_state(state)
        return {"waves": waves}
    if args.command == "screens":  # read-only
        items = slice_screens(state)
        if args.ident is not None:
            slice_row(state, args.ident)
            items = [item for item in items if item["id"] == args.ident]
        result: dict[str, Any] = {"slices": items}
        if args.text:
            result["text"] = screens_text(items)
        return result
    if args.command == "todo":
        require_home(state, root)
        todo_path = root / "TODOS.md"
        text, newline = _read_text_keep_newline(todo_path)
        if args.action == "add":
            if args.ident is not None:
                raise RoadmapError("todo add takes no slice id; it reads every slice from --from <triage.json>")
            if not args.source:
                raise RoadmapError("todo add needs --from <triage.json>")
            source = Path(args.source)
            triage = json.loads((source if source.is_absolute() else cwd / source).read_text(encoding="utf-8-sig"))
            new_text, added = todo_add(text, state.slug, triage.get("slices", []))
            if new_text != text:
                _write_text(todo_path, new_text, newline)
            append_log(state, f"todo: {len(added['added'])} added, {len(added['marked'])} marked")
            save_state(state)
            return {"path": todo_path.as_posix(), **added}
        if args.action == "sync":
            if args.ident is not None or args.source:
                raise RoadmapError("todo sync takes no slice id and no --from; the left-over items come with --later-from")
            later = None
            if args.later_from:
                source = Path(args.later_from)
                later = parse_later_items(
                    (source if source.is_absolute() else cwd / source).read_text(encoding="utf-8-sig"), state,
                )
            new_text, synced = todo_sync(text, state.slug, follow_up_items(state), later)
            written = new_text is not text
            if written:
                _write_text(todo_path, new_text, newline)
                append_log(state, f"todo sync: {len(synced['added'])} added, {len(synced['changed'])} changed")
                save_state(state)
            return {"path": todo_path.as_posix(), **synced, "written": written}
        if args.later_from:
            raise RoadmapError(f"todo {args.action} takes no --later-from; todo sync does")
        if args.ident is None:
            raise RoadmapError("todo tick needs a slice id")
        slice_row(state, args.ident)
        new_text, ticked = todo_tick(text, state.slug, args.ident)
        if ticked:
            _write_text(todo_path, new_text, newline)
            append_log(state, f"todo {args.ident} ticked")
            save_state(state)
        return {"ticked": ticked}
    if args.command == "tail":
        require_home(state, root)
        note = Path(args.note) if args.note else None
        return tail_paths(root, note if note is None or note.is_absolute() else cwd / note)
    if args.command == "collisions":
        require_home(state, root)
        no_fetch = gs._env_off("ROADMAP_NO_FETCH") or gs._env_off("GITSTATE_NO_FETCH")
        remote = not no_fetch and gs.has_origin(root)
        renamed = resolve_collisions(state, root, remote)
        if renamed:
            for old, new in renamed.items():
                append_log(state, f"renamed {old} -> {new} (branch exists)")
            save_state(state)  # first: a refusal leaves TODOS.md untouched too
            todo_path = root / "TODOS.md"
            text, newline = _read_text_keep_newline(todo_path)
            new_text = text
            for old, new in renamed.items():
                new_text = new_text.replace(todo_marker(state.slug, old), todo_marker(state.slug, new))
            if new_text != text:
                _write_text(todo_path, new_text, newline)
        return {"renamed": renamed, "remote_checked": remote}
    if args.command == "gates" and (args.action == "later") != (args.ident is not None):
        raise RoadmapError("gates later takes one gate id; auto-tick and ready take none")
    if args.command == "gates" and args.action == "later":
        require_home(state, root)
        result = gate_later(state, args.ident)
        if result["moved"]:
            save_state(state)
            you_write(state, root)
        return result
    if args.command == "gates" and args.action == "ready":
        require_home(state, root)
        payload = gather_status(root, args.slug, None, use_gh=True)
        result = announce_ready_gates(state, payload)
        if result["ready"]:
            save_state(state)
            you_write(state, root, {s["id"] for s in payload["slices"] if s["status"] == "merged"})
        return result
    if args.command == "gates":
        require_home(state, root)
        source = state.header["setup-env-source"]
        env_path = (Path(source) if Path(source).is_absolute() else root / source) if source else root / ".env"
        ticked = auto_tick_gates(state, env_path)
        if ticked:
            save_state(state)
        you_write(state, root)
        return {"ticked": ticked}
    if args.command == "plan-check":  # read-only
        return plan_check(state, root, args.ident)
    if args.command == "codex":  # the state file is read only; the prompt and result files are written
        out = Path(args.out)
        out = out if out.is_absolute() else cwd / out
        if args.action == "prompt":
            text = codex_prompt(state, root, args.ident)
            out.parent.mkdir(parents=True, exist_ok=True)
            _write_text(out, text, "\n")
            return {"id": args.ident, "out": out.as_posix()}
        return codex_run(state, root, args.ident, out, args.timeout_min, args.again)
    if args.command == "baseline":  # capture, reuse and compare --record write, so they need home
        if args.action == "reuse":
            if args.source is not None or args.exit_code is not None or args.record:
                raise RoadmapError("baseline reuse takes no --from, --exit or --record")
            require_home(state, root)
            return baseline_reuse(state, root)
        if args.source is None:
            args.baseline_parser.error("the following arguments are required: --from")
        if args.record and args.action != "compare":
            raise RoadmapError("--record goes with baseline compare")
        source = Path(args.source)
        text = (source if source.is_absolute() else cwd / source).read_text(encoding="utf-8", errors="replace")
        not_started = check_not_started(text, args.exit_code)  # before any write: no baseline from it
        if not_started:
            raise RoadmapError(not_started)
        ids = failure_ids(text)
        if args.action == "capture":
            require_home(state, root)
            store_baseline(state, ids)
            save_state(state)
            return {"failures": ids}
        result = baseline_compare(state, ids)
        if args.record:
            require_home(state, root)
            if record_flaky(state, result["known"]):
                save_state(state)
        return result
    if args.command == "integrate":  # order is read-only; record writes, so it needs home
        trunk = gs.detect_trunk(root, gs.detect_main_branch(root))["trunk"] or "main"
        if (args.source is not None or args.exit_code is not None) and args.action not in ("tip", "probe"):
            raise RoadmapError("--from and --exit go with integrate tip and integrate probe")
        if args.at is not None and args.action != "probe":
            raise RoadmapError("--at goes with integrate probe")
        if args.to is not None and args.action != "problem":
            raise RoadmapError("--to goes with integrate problem")
        if args.action == "steps":
            return integrate_steps(state, root, trunk)
        if args.action == "problem":
            require_home(state, root)
            if args.pr is not None or args.via is not None or args.ident is not None or args.more or args.source is not None:
                raise RoadmapError("integrate problem takes --to <file> only")
            if args.to is None:
                raise RoadmapError("integrate problem needs --to <file>")
            sink = Path(args.to)
            return integrate_problem(state, root, trunk, sink if sink.is_absolute() else cwd / sink)
        if args.action == "probe":
            require_home(state, root)
            if args.pr is not None or args.via is not None or args.ident is not None or args.more:
                raise RoadmapError("integrate probe takes --at <sha>, --from <file> and --exit <code> only")
            if args.at is None or args.source is None:
                raise RoadmapError("integrate probe needs --at <sha> and --from <file>")
            source = Path(args.source)
            return integrate_probe(state, root, trunk, args.at, source if source.is_absolute() else cwd / source, args.exit_code)
        if args.action == "step":
            require_home(state, root)
            if args.ident is None or not args.more or len(args.more) > 2:
                raise RoadmapError("integrate step needs <wave> <kind> [<slice id>]")
            head = None
            if args.more[0] in ("checks-passed", "checks-failed"):  # the integration branch's head, when it is there
                branch = integration_target(state, root)["branch"]
                found = gs._git_out(["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}^{{commit}}"], root)
                head = found if found and re.fullmatch(r"[0-9a-f]{40}", found) else None
            result = integrate_step(
                state, args.ident, args.more[0], args.more[1] if len(args.more) > 1 else None, via=args.via, pr=args.pr,
                sha=head,
            )
            save_state(state)
            return result
        if args.action == "tip":
            require_home(state, root)
            if args.pr is not None or args.via is not None or args.ident is not None or args.more:
                raise RoadmapError("integrate tip takes --from <file> and --exit <code> only")
            if args.source is None:
                raise RoadmapError("integrate tip needs --from <file>")
            source = Path(args.source)
            return integrate_tip(state, root, trunk, source if source.is_absolute() else cwd / source, args.exit_code)
        if args.pr is not None and args.action not in ("record", "step"):
            raise RoadmapError("--pr goes with integrate record")
        if args.ident is not None and args.action != "carried":
            raise RoadmapError("a slice id goes with integrate carried")
        if args.action == "order":
            return integrate_order(state, root, trunk)
        if args.action == "carried":
            if args.ident is None:
                raise RoadmapError("integrate carried needs a slice id")
            return integrate_carried(state, root, trunk, args.ident)
        require_home(state, root)
        if args.pr is None:
            raise RoadmapError("integrate record needs --pr <n>")
        target = integrate_order(state, root, trunk)
        append_log(state, f"integration PR #{args.pr} merged {target['branch']} (wave {target['wave']})")
        save_state(state)
        return {"pr": args.pr, "branch": target["branch"]}
    if args.command == "worktrees":
        require_home(state, root)
        trunk = gs.detect_trunk(root, gs.detect_main_branch(root))["trunk"] or "main"
        return remove_worktrees(state, root, trunk)
    if args.command == "board":
        require_home(state, root)
        if args.action in ("stop", "freeze"):
            if args.port is not None:
                raise RoadmapError("--port goes with board start")
            return board_stop(state) if args.action == "stop" else board_freeze(state)
        return board_start(state, args.port)
    raise RoadmapError(f"unknown command {args.command}")


def main(argv: list[str] | None = None) -> int:
    # a cp1252 pipe cannot encode every exception text; one odd character must not kill `watch`
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    parser = build_parser()
    args, extra = parser.parse_known_args(argv)
    if extra:
        # Python 3.9 to 3.11 take no `nargs="*"` positionals after an option: in `set slice <id> --blocked-from <f>
        # k=v` the pairs after the option are left over. They are `set` pairs; anything else stays an error.
        if args.command != "set" or any(item.startswith("-") for item in extra):
            parser.error(f"unrecognized arguments: {' '.join(extra)}")
        args.pairs = [*args.pairs, *extra]
    set_data_option(args.data)
    try:
        if args.command == "gitstate":  # the sibling script prints its own JSON
            return gitstate_passthrough(args.args)
        if args.command == "wiki":
            return wiki_passthrough(args.action, args.args, Path.cwd())
        if args.command == "watch":  # prints its own event lines, never JSON
            root = _root(Path.cwd())
            require_home(load_state(root, args.slug), root)
            return watch(root, args.slug, args.interval, args.once, args.reset, split_list(args.forget), args.gh)
        if args.command == "brief":  # plain text, never JSON: UTF-8 bytes whatever the console's code page
            live = split_list(args.live) if args.live is not None else None
            return write_utf8(brief_of(Path.cwd(), args.slug, use_gh=not args.no_gh, live_ids=live))
        payload = _dispatch(args, Path.cwd())
    except PluginMissing as exc:  # one plain line with the fix, never JSON, never a traceback
        print(str(exc), file=sys.stderr)
        return 1
    except (RoadmapError, gs.GitStateError, OSError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}, indent=2))
        return 1
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    # doctor's board selftest imports this module by name: let it find this copy, not load a second
    sys.modules.setdefault("roadmap_state", sys.modules[__name__])
    sys.exit(main())
