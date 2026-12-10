#!/usr/bin/env python3
"""Deterministic git state probe for the /roadgit skill.

Prints a single JSON object on stdout describing the working tree, the
branch's relationship to its upstream and to the default branch, any open or
merged pull request, and a recommended next action.

Subcommands
-----------
state       full working-tree / branch / PR state plus a recommended action
worktrees      linked worktrees, the branches still to integrate into the trunk;
               ``--approved PATH...`` adds ``approved_removal`` (remove / new)
release-state  what merging the trunk into main would ship (``/roadgit:release``)
vtag-next      the next ``V<major>.<minor>`` release tag
prod-state     where the ``prod`` ref sits relative to a target commit

Environment
-----------
GITSTATE_NO_GH      skip every ``gh`` call
GITSTATE_NO_FETCH   skip the best-effort ``git fetch origin`` and ``ls-remote``

All failures are reported as ``{"error": "..."}`` on stdout with exit code 1.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath
from typing import Any

# Raised by hand whenever a name another plugin imports is removed or changes meaning.
API_VERSION: int = 1

DEFAULT_TIMEOUT: int = 30
FETCH_TIMEOUT: int = 60

MAX_SAFE_BYTES: int = 5 * 1024 * 1024
MAX_SCAN_BYTES: int = 1024 * 1024
BINARY_SNIFF_BYTES: int = 8192

# keys and certificates, and local database and data files; any other file over
# MAX_SAFE_BYTES is flagged by its size, whatever its suffix
RISKY_SUFFIXES: frozenset[str] = frozenset(
    {".pem", ".key", ".p12", ".pfx", ".sqlite", ".sqlite3", ".db", ".duckdb", ".parquet", ".wal"}
)
ENV_ALLOWLIST: frozenset[str] = frozenset({".env.example", ".env.template"})

SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("anthropic api key", re.compile(r"sk-ant-[A-Za-z0-9_-]{20,}")),
    ("aws access key id", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("github personal access token", re.compile(r"ghp_[A-Za-z0-9]{36}")),
    ("private key block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
)

FAILING_CONCLUSIONS: frozenset[str] = frozenset(
    {"FAILURE", "ERROR", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE"}
)
FAILING_STATES: frozenset[str] = frozenset({"FAILURE", "ERROR"})
PENDING_STATES: frozenset[str] = frozenset({"PENDING", "EXPECTED"})
BLOCKING_MERGE_STATES: frozenset[str] = frozenset({"BLOCKED", "DIRTY", "BEHIND", "UNSTABLE"})
UNSETTLED_MERGE_STATES: frozenset[str] = frozenset({"", "UNKNOWN"})

INTEGRATION_PREFIX: str = "feature/integrate-"

V_TAG_RE: re.Pattern[str] = re.compile(r"^V(\d+)\.(\d+)$")
LOG_CAP: int = 50


class GitStateError(RuntimeError):
    """Raised when the probe cannot produce a usable answer."""


# --------------------------------------------------------------------------
# process helpers
# --------------------------------------------------------------------------


def _run(
    args: list[str], cwd: Path, timeout: int = DEFAULT_TIMEOUT
) -> subprocess.CompletedProcess[str]:
    """Run a command in ``cwd``, decoding output as UTF-8 with replacement.

    ``text=True`` would decode using the console codepage, which is cp1252 on
    Windows and raises on non-ASCII commit subjects.
    """
    try:
        return subprocess.run(
            args,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            cwd=str(cwd),
            timeout=timeout,
        )
    except FileNotFoundError as exc:
        raise GitStateError(f"executable not found: {args[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise GitStateError(f"{args[0]} timed out after {timeout}s: {' '.join(args[1:])}") from exc
    except OSError as exc:
        raise GitStateError(f"failed to run {args[0]}: {exc}") from exc


def _git(
    args: list[str], cwd: Path, timeout: int = DEFAULT_TIMEOUT
) -> subprocess.CompletedProcess[str]:
    return _run(["git", *args], cwd, timeout)


def _git_out(args: list[str], cwd: Path) -> str | None:
    """Return stripped stdout, or None when git exits non-zero."""
    proc = _git(args, cwd)
    if proc.returncode != 0:
        return None
    return proc.stdout.strip()


def repo_root(cwd: Path) -> Path:
    """Absolute path of the enclosing work tree."""
    top = _git_out(["rev-parse", "--show-toplevel"], cwd)
    if top is None:
        raise GitStateError("not a git repository")
    return Path(top)


def current_branch(cwd: Path) -> str | None:
    """The checked-out branch's name; None when HEAD is detached or git fails.

    ``rev-parse --abbrev-ref HEAD`` prints ``heads/<b>`` when a tag is also named ``<b>``,
    so read the symbolic ref and strip ``refs/heads/`` instead.
    """
    ref = _git_out(["symbolic-ref", "--quiet", "HEAD"], cwd)
    if not ref or not ref.startswith("refs/heads/"):
        return None
    return ref[len("refs/heads/") :]


def detect_main_branch(cwd: Path) -> str | None:
    """The default branch: local ``main``, else local ``master``, else origin's HEAD."""
    for name in ("main", "master"):
        if _git(["show-ref", "--verify", "--quiet", f"refs/heads/{name}"], cwd).returncode == 0:
            return name
    head = _git_out(["symbolic-ref", "--short", "refs/remotes/origin/HEAD"], cwd)
    if head:
        return head[len("origin/") :] if head.startswith("origin/") else head
    return None


# --------------------------------------------------------------------------
# pure helpers
# --------------------------------------------------------------------------


def is_risky(path: str, size_bytes: int | None) -> bool:
    """True when a path looks like a secret, a data artifact, or a big blob."""
    pure = PurePosixPath(path.replace("\\", "/"))
    lowered = pure.name.lower()
    if lowered.startswith(".env") and lowered not in ENV_ALLOWLIST:
        return True
    if pure.suffix.lower() in RISKY_SUFFIXES:
        return True
    if "credential" in lowered or "secret" in lowered:
        return True
    if size_bytes is not None and size_bytes > MAX_SAFE_BYTES:
        return True
    return False


def scan_secrets(text: str) -> list[str]:
    """Names of the credential patterns that appear in ``text``."""
    return [name for name, pattern in SECRET_PATTERNS if pattern.search(text)]


def _check_name(entry: dict[str, Any]) -> str:
    for key in ("name", "context", "workflowName"):
        value = entry.get(key)
        if isinstance(value, str) and value:
            return value
    return "unnamed check"


def summarise_checks(rollup: Any) -> dict[str, Any]:
    """Fold a ``statusCheckRollup`` list into totals plus failing/pending names."""
    failing: list[str] = []
    pending: list[str] = []
    entries = rollup if isinstance(rollup, list) else []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        conclusion = str(entry.get("conclusion") or "").upper()
        status = entry.get("status")
        status_upper = str(status).upper() if isinstance(status, str) and status else None
        state = str(entry.get("state") or "").upper()
        name = _check_name(entry)
        if conclusion in FAILING_CONCLUSIONS or state in FAILING_STATES:
            failing.append(name)
        elif (status_upper is not None and status_upper != "COMPLETED") or state in PENDING_STATES:
            pending.append(name)
    return {"total": len(entries), "failing": failing, "pending": pending}


def normalise_pr(raw: dict[str, Any]) -> dict[str, Any]:
    """Reduce one ``gh pr list`` record to the fields the skill reasons about."""
    state = str(raw.get("state") or "").upper() or None
    return {
        "number": raw.get("number"),
        "url": raw.get("url"),
        "state": state,
        "merged_at": raw.get("mergedAt"),
        "mergeable": raw.get("mergeable"),
        "merge_state_status": raw.get("mergeStateStatus"),
        "checks": summarise_checks(raw.get("statusCheckRollup")),
        "base": raw.get("baseRefName"),
        "head": raw.get("headRefName"),
        "cross_repo": bool(raw.get("isCrossRepository")),
    }


def select_pr(records: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The open pull request, else the most recently merged one, else None.

    A fork's pull request is never this branch's, even on a head of the same name.
    """
    normalised = [normalise_pr(record) for record in records if isinstance(record, dict)]
    normalised = [pr for pr in normalised if not pr["cross_repo"]]
    for pr in normalised:
        if pr["state"] == "OPEN":
            return pr
    merged = [pr for pr in normalised if pr["state"] == "MERGED"]
    if merged:
        return max(merged, key=lambda pr: str(pr.get("merged_at") or ""))
    return None


def next_vtag(tags: list[str], major: bool = False) -> dict[str, Any]:
    """Highest numeric ``V<major>.<minor>`` tag and the next one to cut."""
    parsed: list[tuple[int, int, str]] = []
    for tag in tags:
        match = V_TAG_RE.match(tag)
        if match is not None:
            parsed.append((int(match.group(1)), int(match.group(2)), tag))
    if not parsed:
        return {"latest": None, "proposed": "V1.0"}
    top_major, top_minor, latest = max(parsed)
    proposed = f"V{top_major + 1}.0" if major else f"V{top_major}.{top_minor + 1}"
    return {"latest": latest, "proposed": proposed}


def parse_worktrees(porcelain: str) -> list[dict[str, Any]]:
    """Parse ``git worktree list --porcelain`` into one record per work tree.

    Records are separated by blank lines. ``locked`` and ``prunable`` are False
    when absent, the reason git gave when it gave one, else True.
    """
    entries: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in porcelain.splitlines():
        line = line.rstrip("\r")
        if not line.strip():
            current = None
            continue
        keyword, _, value = line.partition(" ")
        value = value.strip()
        if keyword == "worktree":
            current = {
                "path": value,
                "head": None,
                "branch": None,
                "detached": False,
                "bare": False,
                "locked": False,
                "prunable": False,
            }
            entries.append(current)
        elif current is None:
            continue
        elif keyword == "HEAD":
            current["head"] = value or None
        elif keyword == "branch":
            prefix = "refs/heads/"
            current["branch"] = value[len(prefix) :] if value.startswith(prefix) else value
        elif keyword in ("detached", "bare"):
            current[keyword] = True
        elif keyword in ("locked", "prunable"):
            current[keyword] = value or True
    return entries


def _action(
    action: str,
    reason: str,
    needs_confirm: bool = False,
    target: dict[str, Any] | None = None,
) -> dict[str, Any]:
    result: dict[str, Any] = {"action": action, "reason": reason, "needs_confirm": needs_confirm}
    if target is not None:
        result["target"] = target
    return result


def _pr_target(pr: dict[str, Any], with_base: bool = False) -> dict[str, Any]:
    """The slice of a pull request an action's ``target`` carries."""
    target: dict[str, Any] = {
        "number": pr.get("number"),
        "head": pr.get("head"),
        "url": pr.get("url"),
    }
    if with_base:
        target["base"] = pr.get("base")
    return target


def _pr_label(pr: dict[str, Any]) -> str:
    head = pr.get("head")
    return f"#{pr.get('number')}" + (f" ({head})" if head else "")


def _merge_readiness(pr: dict[str, Any]) -> dict[str, Any]:
    """ask_merge for a green PR, else the matching flag_pr_not_ready or flag_fork_pr."""
    checks = pr.get("checks") or {}
    label = _pr_label(pr)
    target = _pr_target(pr, with_base=True)
    if pr.get("cross_repo"):
        return _action(
            "flag_fork_pr",
            f"Pull request {label} comes from a fork. roadgit never merges a fork's pull request; "
            "review it and merge it on GitHub yourself.",
            target=target,
        )
    if blocks_merge(pr) or checks.get("failing") or checks.get("pending"):
        return _action(
            "flag_pr_not_ready", f"Pull request {label} is not ready to merge.", target=target
        )
    if str(pr.get("merge_state_status") or "").upper() in UNSETTLED_MERGE_STATES:
        return _action(
            "flag_pr_not_ready",
            f"GitHub is still computing mergeability for {label}; run /roadgit again in a moment.",
            target=target,
        )
    return _action("ask_merge", f"Pull request {label} is green and mergeable.", True, target=target)


def blocks_merge(pr: dict[str, Any]) -> bool:
    """True when GitHub's merge signals say the pull request cannot merge."""
    status = str(pr.get("merge_state_status") or "").upper()
    mergeable = str(pr.get("mergeable") or "").upper()
    return status in BLOCKING_MERGE_STATES or mergeable == "CONFLICTING"


def _risky_reason(risky_paths: list[str], risky_content: list[str]) -> str:
    parts: list[str] = []
    if risky_paths:
        parts.append(f"risky paths {', '.join(risky_paths)}")
    if risky_content:
        parts.append(f"credentials in {', '.join(risky_content)}")
    return f"Uncommitted changes include {'; '.join(parts)}."


def decide(state: dict[str, Any]) -> dict[str, Any]:
    """Pick the single next action for the given state. First match wins.

    Every action carries ``trunk``, the ladder's base branch, so the skill can
    name it without re-deriving it.
    """
    result = _choose(state)
    result["trunk"] = state.get("trunk", state.get("main_branch"))
    return result


def _trunk_worktree_missing(state: dict[str, Any]) -> dict[str, Any]:
    """The flag for a trunk worktree git still registers but whose folder is gone."""
    trunk = state.get("trunk", state.get("main_branch"))
    path = state.get("trunk_checked_out_in")
    return _action(
        "flag_trunk_worktree_missing",
        f"The worktree holding {trunk} at {path} is registered but missing. "
        "Prune it: git worktree prune",
        target={"path": path},
    )


def _switch_or_follow(state: dict[str, Any], reason: str) -> dict[str, Any]:
    """``switch_trunk``, or ``follow_trunk`` when another worktree holds a trunk.

    git refuses to check out a branch another tree has checked out, so in a
    trunk repo the ladder moves to that tree (home) and keeps climbing there.
    A plain repo never follows: its trunk is main, often the user's own tree.
    """
    main_branch = state.get("main_branch")
    trunk = state.get("trunk", main_branch)
    path = state.get("trunk_checked_out_in")
    if not path or trunk == main_branch:
        return _action("switch_trunk", reason)
    if state.get("trunk_worktree_missing"):
        return _trunk_worktree_missing(state)
    dirty_count = int(state.get("trunk_worktree_dirty") or 0)
    held = f" ({dirty_count} uncommitted)" if dirty_count else ""
    return _action(
        "follow_trunk",
        f"{trunk} is checked out in {path}{held}; the ladder continues there.",
        target={"path": path, "dirty_count": dirty_count},
    )


def _choose(state: dict[str, Any]) -> dict[str, Any]:
    pr = state.get("pr")
    pr_state = pr.get("state") if isinstance(pr, dict) else None
    branch = state.get("branch")
    main_branch = state.get("main_branch")
    trunk = state.get("trunk", main_branch)
    on_main = bool(state.get("on_main"))
    on_trunk = bool(state.get("on_trunk"))
    # A feature branch is anything that is neither the trunk nor main.
    on_feature = not on_main and not on_trunk
    risky = state.get("risky_paths") or []
    risky_content = state.get("risky_content") or []
    dirty = state.get("dirty") or []
    ahead = int(state.get("ahead") or 0)
    behind = int(state.get("behind") or 0)
    ahead_of_trunk = int(state.get("ahead_of_trunk") or 0)
    trunk_ahead = int(state.get("trunk_ahead_of_origin") or 0)
    trunk_behind = int(state.get("trunk_behind_origin") or 0)
    candidates = state.get("trunk_candidates") or []
    worktrees_pending = state.get("worktrees_pending") or []
    # In a trunk repo main is the release branch: a PR into it is a release.
    trunk_repo = trunk != main_branch
    main_ahead = int(state.get("main_ahead_of_origin") or 0)
    main_behind = int(state.get("main_behind_origin") or 0)

    if risky or risky_content:
        return _action("flag_risky_files", _risky_reason(risky, risky_content))
    if state.get("detached"):
        return _action("flag_detached", "HEAD is detached, so no branch can be updated.")
    if main_branch is None:
        return _action(
            "flag_no_main", "No main or master branch was found, so nothing can be compared."
        )
    if state.get("trunk_missing"):
        return _action(
            "flag_trunk_missing",
            f"The configured roadmap.trunk value {trunk} does not exist locally or on origin.",
        )
    if not state.get("trunk_configured") and candidates:
        return _action(
            "flag_trunk_unset",
            f"origin has {', '.join(candidates)} but no trunk is configured. "
            f"Set it with: git config roadmap.trunk {candidates[0]} "
            f"(or git config roadmap.trunk {main_branch} to keep {main_branch}).",
        )
    if state.get("trunk_configured") and trunk_repo and not state.get("trunk_on_origin", True):
        return _action(
            "flag_trunk_unpushed",
            f"The trunk {trunk} is not on origin, so no pull request can target it. "
            f"Push it: git push -u origin {trunk}",
        )
    if dirty and (on_main or on_trunk):
        return _action(
            "branch_then_commit", f"There are uncommitted changes on {branch or main_branch}."
        )
    if dirty:
        return _action("commit_push", "The working tree has uncommitted changes.")
    if on_feature and (state.get("upstream") is None or ahead > 0):
        return _action("push", "The branch has commits the remote does not have.")
    if on_feature and behind > 0:
        return _action("flag_diverged", "The branch is behind its upstream.")
    if pr_state == "OPEN" and trunk_repo and pr.get("base") == main_branch:
        return _action(
            "flag_pr_wrong_base",
            f"Pull request {_pr_label(pr)} targets {pr.get('base')}, not the trunk {trunk}. "
            f"Retarget it: gh pr edit {pr.get('number')} --base {trunk}",
            target=_pr_target(pr, with_base=True),
        )
    if on_feature and pr_state in (None, "CLOSED") and ahead_of_trunk > 0 and worktrees_pending:
        names = [str(entry.get("branch")) for entry in worktrees_pending]
        return _action(
            "ask_slice_pr",
            f"{branch} is pushed and {len(names)} other worktree "
            f"{'branch is' if len(names) == 1 else 'branches are'} pending "
            f"({', '.join(names)}). Open a PR for this slice alone, or integrate?",
            True,
            target={"branch": branch, "pending": names},
        )
    if on_feature and pr_state in (None, "CLOSED") and ahead_of_trunk > 0:
        if not state.get("gh_available"):
            return _action(
                "flag_no_gh", "A pull request is needed but the GitHub CLI is unavailable."
            )
        return _action("open_pr", "The branch has unmerged work and no open pull request.")
    if pr_state == "OPEN":
        return _merge_readiness(pr)
    if trunk_behind > 0 and trunk_ahead == 0:
        if state.get("trunk_checked_out_in") and state.get("trunk_worktree_missing"):
            return _trunk_worktree_missing(state)
        return _action("ff_trunk", f"{trunk} is behind origin and can fast-forward.")
    if trunk_ahead > 0 and trunk_behind == 0:
        return _action("push_trunk", f"{trunk} has unpushed commits.")
    if trunk_ahead > 0 and trunk_behind > 0:
        return _action("flag_trunk_diverged", f"{trunk} has diverged from origin.")
    if on_feature and pr_state == "MERGED" and ahead_of_trunk == 0:
        return _switch_or_follow(state, "The pull request merged and the branch has no new work.")
    if on_feature and pr_state == "MERGED" and ahead_of_trunk > 0:
        return _action("open_pr", "There is new work on the branch since its pull request merged.")
    if on_main and trunk_repo and main_ahead > 0:
        return _action(
            "flag_main_ahead",
            f"{main_branch} has local commits the ladder never pushes; in a trunk repo "
            f"{main_branch} only changes through /roadgit:release.",
        )
    if on_main and trunk_repo and not dirty and main_behind > 0 and main_ahead == 0:
        return _action(
            "ff_main",
            f"{main_branch} is behind origin; fast-forward it (release branch, pull only).",
        )
    if on_main and trunk_repo and not dirty:
        return _switch_or_follow(
            state, f"{main_branch} is the release branch; {trunk} is the trunk."
        )
    if len(worktrees_pending) >= 2:
        pending_names = ", ".join(str(entry.get("branch")) for entry in worktrees_pending)
        return _action(
            "flag_worktrees_pending",
            f"{len(worktrees_pending)} worktree branches are unmerged: {pending_names}. "
            "Run /roadgit:integrate.",
        )
    # A PR into main while a trunk is configured is a release, which
    # /roadgit:release owns; a fork's PR is never merged and never blocks the
    # ladder; every other open PR is the ladder's to merge.
    open_prs = [
        candidate
        for candidate in (state.get("open_prs") or [])
        if isinstance(candidate, dict) and candidate.get("state") == "OPEN"
    ]
    others = [
        candidate
        for candidate in open_prs
        if not candidate.get("cross_repo")
        and not (trunk_repo and candidate.get("base") == main_branch)
    ]
    if len(others) == 1:
        return _merge_readiness(others[0])
    if len(others) > 1:
        labels = ", ".join(_pr_label(candidate) for candidate in others)
        return _action(
            "flag_multiple_prs", f"Several pull requests are open: {labels}. Say which to merge."
        )
    reason = "Nothing to do; the tree and branches are in sync."
    for release in state.get("release_prs") or []:
        if isinstance(release, dict) and not release.get("cross_repo"):
            reason += f" Release PR {_pr_label(release)} is open; /roadgit:release."
    for fork in open_prs:
        if fork.get("cross_repo"):
            reason += (
                f" Pull request {_pr_label(fork)} is open from a fork; roadgit never merges it:"
                " review and merge it on GitHub."
            )
    return _action("clean", reason)


# --------------------------------------------------------------------------
# git readers
# --------------------------------------------------------------------------


def _unquote_path(field: str) -> str:
    """Undo git's C-style quoting for paths with special characters."""
    if len(field) < 2 or not (field.startswith('"') and field.endswith('"')):
        return field
    body = field[1:-1]
    try:
        return body.encode("latin-1").decode("unicode_escape").encode("latin-1").decode("utf-8")
    except (UnicodeDecodeError, UnicodeEncodeError):
        return body


def dirty_paths(cwd: Path) -> list[str]:
    """Staged, unstaged and untracked paths, in git's own order."""
    proc = _git(["status", "--porcelain=v1", "--untracked-files=all"], cwd)
    if proc.returncode != 0 or not proc.stdout:
        return []
    paths: list[str] = []
    # Never strip the whole payload: the leading column is significant, and a
    # line such as " M CLAUDE.md" would lose its first path character.
    for line in proc.stdout.splitlines():
        if len(line) < 4:
            continue
        field = line[3:]
        if " -> " in field:
            field = field.split(" -> ", 1)[1]
        path = _unquote_path(field.strip())
        if path and path not in paths:
            paths.append(path)
    return paths


def untracked_paths(cwd: Path) -> list[str]:
    """Files git does not track and .gitignore does not cover."""
    out = _git_out(["ls-files", "--others", "--exclude-standard"], cwd)
    if not out:
        return []
    return [line.strip() for line in out.splitlines() if line.strip()]


def _size_of(root: Path, path: str) -> int | None:
    try:
        return (root / path).stat().st_size
    except OSError:
        return None


def added_lines_by_path(diff: str) -> dict[str, list[str]]:
    """Group the added lines of a unified diff by the file they land in."""
    grouped: dict[str, list[str]] = {}
    current: str | None = None
    for line in diff.splitlines():
        if line.startswith("+++ "):
            target = line[4:].strip()
            if target == "/dev/null":
                current = None
            else:
                current = _unquote_path(target[2:] if target.startswith("b/") else target)
        elif current is not None and line.startswith("+"):
            grouped.setdefault(current, []).append(line[1:])
    return grouped


def _findings(path: str, text: str, into: list[str]) -> None:
    for name in scan_secrets(text):
        entry = f"{path}: {name}"
        if entry not in into:
            into.append(entry)


def scan_working_tree(root: Path, untracked: list[str]) -> list[str]:
    """Credential patterns in staged/unstaged additions and untracked text files."""
    findings: list[str] = []
    proc = _git(["diff", "HEAD"], root)
    if proc.returncode == 0 and proc.stdout:
        for path, lines in added_lines_by_path(proc.stdout).items():
            _findings(path, "\n".join(lines), findings)
    for path in untracked:
        target = root / path
        try:
            if target.stat().st_size > MAX_SCAN_BYTES:
                continue
            data = target.read_bytes()
        except OSError:
            continue
        if b"\x00" in data[:BINARY_SNIFF_BYTES]:
            continue
        _findings(path, data.decode("utf-8", "replace"), findings)
    return findings


def _left_right(args: list[str], cwd: Path) -> tuple[int, int]:
    """Parse ``git rev-list --left-right --count`` output; (0, 0) on failure."""
    out = _git_out(args, cwd)
    if not out:
        return (0, 0)
    parts = out.split()
    if len(parts) != 2:
        return (0, 0)
    try:
        return (int(parts[0]), int(parts[1]))
    except ValueError:
        return (0, 0)


def _count(args: list[str], cwd: Path) -> int:
    out = _git_out(args, cwd)
    if not out:
        return 0
    try:
        return int(out.split()[0])
    except (ValueError, IndexError):
        return 0


def _ref_exists(ref: str, cwd: Path) -> bool:
    return _git(["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], cwd).returncode == 0


def _is_ancestor(older: str, newer: str, cwd: Path) -> bool:
    return _git(["merge-base", "--is-ancestor", older, newer], cwd).returncode == 0


def resolve_main_ref(main_branch: str | None, cwd: Path) -> str | None:
    """Prefer ``origin/<main>`` over the local branch, which may be stale.

    The local fallback is ``refs/heads/<main>``: a bare name would resolve to a tag of the
    same name, and callers hand the result straight to git.
    """
    if main_branch is None:
        return None
    if _ref_exists(f"refs/remotes/origin/{main_branch}", cwd):
        return f"origin/{main_branch}"
    if _ref_exists(f"refs/heads/{main_branch}", cwd):
        return f"refs/heads/{main_branch}"
    return None


TRUNK_CONFIG_KEY: str = "roadmap.trunk"
TRUNK_CANDIDATES: tuple[str, ...] = ("dev", "develop", "development", "feature/dev")


def detect_trunk(root: Path, main_branch: str | None) -> dict[str, Any]:
    """The ladder's base branch: ``roadmap.trunk`` when set, else the default branch.

    ``candidates`` lists dev-like branches on origin, computed only when the key
    is unset, so the skill can ask the user to choose once per clone.
    """
    configured = _git_out(["config", "--get", TRUNK_CONFIG_KEY], root)
    if configured:
        missing = not (
            _ref_exists(f"refs/heads/{configured}", root)
            or _ref_exists(f"refs/remotes/origin/{configured}", root)
        )
        return {"trunk": configured, "configured": True, "candidates": [], "missing": missing}
    candidates = [
        name for name in TRUNK_CANDIDATES if _ref_exists(f"refs/remotes/origin/{name}", root)
    ]
    return {"trunk": main_branch, "configured": False, "candidates": candidates, "missing": False}


def resolve_trunk_ref(trunk: str | None, cwd: Path) -> str | None:
    """Prefer ``origin/<trunk>`` over the local branch, exactly as for main."""
    return resolve_main_ref(trunk, cwd)


def _origin_pair(branch: str | None, root: Path) -> tuple[int, int]:
    """(behind, ahead) of ``branch`` against ``origin/<branch>``; (0, 0) if either is absent."""
    if branch is None:
        return (0, 0)
    remote, local = f"refs/remotes/origin/{branch}", f"refs/heads/{branch}"
    if not (_ref_exists(remote, root) and _ref_exists(local, root)):
        return (0, 0)
    return _left_right(["rev-list", "--left-right", "--count", f"{remote}...{local}"], root)


def _env_off(name: str) -> bool:
    return os.environ.get(name, "") in ("1", "true", "True")


def gh_enabled() -> bool:
    """False when GITSTATE_NO_GH is set, which skips every gh call."""
    return not _env_off("GITSTATE_NO_GH")


def fetch_enabled() -> bool:
    """False when GITSTATE_NO_FETCH is set, which skips the origin refresh."""
    return not _env_off("GITSTATE_NO_FETCH")


def has_origin(cwd: Path) -> bool:
    out = _git_out(["remote"], cwd)
    return bool(out) and "origin" in out.splitlines()


def maybe_fetch(cwd: Path) -> bool:
    """Best-effort refresh of origin refs; a failure leaves the stale refs in place."""
    if not fetch_enabled() or not has_origin(cwd):
        return False
    try:
        return _git(["fetch", "--quiet", "origin"], cwd, timeout=FETCH_TIMEOUT).returncode == 0
    except GitStateError:
        return False


def gh_available(cwd: Path) -> bool:
    """True when the GitHub CLI is installed and authenticated on github.com. Asked for that
    host only: gh exits 1 when a login on any other host is bad."""
    if not gh_enabled():
        return False
    try:
        return _run(["gh", "auth", "status", "--hostname", "github.com"], cwd).returncode == 0
    except GitStateError:
        return False


PR_FIELDS = (
    "number,url,state,mergedAt,mergeable,mergeStateStatus,statusCheckRollup,baseRefName,headRefName,"
    "isCrossRepository"
)


def fetch_pr(branch: str, cwd: Path) -> dict[str, Any] | None:
    """The pull request for ``branch`` that the skill should act on."""
    proc = _run(
        [
            "gh",
            "pr",
            "list",
            "--head",
            branch,
            "--state",
            "all",
            "--json",
            PR_FIELDS,
            # Forks' PRs on a same-named head are listed too and filtered after.
            "--limit",
            "20",
        ],
        cwd,
    )
    records = _pr_records(proc.stdout if proc.returncode == 0 else "")
    return select_pr(records)


def fetch_open_prs(cwd: Path) -> list[dict[str, Any]]:
    """Every open pull request in the repository, normalised."""
    # Forks' open PRs are listed too and filtered after; room so they never crowd out the owner's.
    proc = _run(
        ["gh", "pr", "list", "--state", "open", "--json", PR_FIELDS, "--limit", "100"], cwd
    )
    records = _pr_records(proc.stdout if proc.returncode == 0 else "")
    return [normalise_pr(record) for record in records if isinstance(record, dict)]


def _pr_records(payload: str) -> list[dict[str, Any]]:
    if not payload.strip():
        return []
    try:
        records = json.loads(payload)
    except json.JSONDecodeError:
        return []
    return records if isinstance(records, list) else []


def _same_path(left: Path, right: Path) -> bool:
    """True when two paths name the same directory, tolerating case and links."""
    try:
        if left.samefile(right):
            return True
    except OSError:
        pass
    return os.path.normcase(str(left.resolve())) == os.path.normcase(str(right.resolve()))


def list_worktrees(
    root: Path,
    trunk: str | None,
    trunk_ref: str | None,
    main_branch: str | None = None,
) -> list[dict[str, Any]]:
    """Every linked work tree, annotated with what integration into the trunk needs.

    ``main_branch`` defaults to ``trunk``; in a trunk repo it is the release
    branch, which is never a slice to integrate or a tree to collapse.
    """
    protected = {name for name in (trunk, main_branch or trunk) if name}
    entries = parse_worktrees(_git_out(["worktree", "list", "--porcelain"], root) or "")
    for index, entry in enumerate(entries):
        path = Path(entry["path"])
        branch = entry["branch"]
        entry["is_primary"] = index == 0
        entry["missing"] = not path.is_dir()
        entry["is_current"] = (not entry["missing"]) and _same_path(path, root)
        # Only another checkout's feature branch can be integrated or collapsed;
        # the current tree, the trunk, main, and bare/detached/missing entries
        # skip the per-entry git calls (``state`` runs this on every rung).
        entry["candidate"] = bool(
            branch
            and branch not in protected
            and not entry["is_current"]
            and not entry["missing"]
            and not entry["bare"]
        )
        entry.update(
            dirty_count=0,
            ahead_of_trunk=0,
            merged_into_trunk=False,
            merged_into_head=False,
            integrated_in=None,
            pending=False,
        )
        if not entry["candidate"]:
            continue
        entry["dirty_count"] = len(dirty_paths(path))
        local = f"refs/heads/{branch}"
        if trunk_ref:
            entry["ahead_of_trunk"] = _count(
                ["rev-list", "--count", f"{trunk_ref}..{local}"], root
            )
            entry["merged_into_trunk"] = _is_ancestor(local, trunk_ref, root)
        entry["merged_into_head"] = _is_ancestor(local, "HEAD", root)
        if entry["ahead_of_trunk"] > 0 and not entry["merged_into_trunk"]:
            entry["integrated_in"] = _integrated_in(branch, root)
        entry["pending"] = bool(
            entry["ahead_of_trunk"] > 0
            and not entry["merged_into_trunk"]
            and not entry["merged_into_head"]
            and entry["integrated_in"] is None
        )
    return entries


def _integrated_in(branch: str, root: Path) -> str | None:
    """The local integration branch that already contains ``branch``, if any."""
    out = _git_out(
        [
            "branch",
            "--list",
            f"{INTEGRATION_PREFIX}*",
            "--contains",
            f"refs/heads/{branch}",
            "--format=%(refname:lstrip=2)",
        ],
        root,
    )
    names = [line.strip() for line in (out or "").splitlines() if line.strip()]
    return names[0] if names else None


def open_integration_branches(trunk_ref: str | None, root: Path) -> list[str]:
    """Local integration branches whose work the trunk does not have yet."""
    out = _git_out(
        ["branch", "--list", f"{INTEGRATION_PREFIX}*", "--format=%(refname:lstrip=2)"], root
    )
    names = [line.strip() for line in (out or "").splitlines() if line.strip()]
    return [
        name for name in names if not (trunk_ref and _is_ancestor(f"refs/heads/{name}", trunk_ref, root))
    ]


def merge_preview(branch: str, root: Path) -> dict[str, Any] | None:
    """Would merging ``branch`` into HEAD conflict? None when git cannot say.

    ``git merge-tree --write-tree`` prints the tree OID, then the conflicted
    paths, then a blank line and informational messages. Exit codes other than
    0 and 1 mean the command is unsupported or errored, not that it conflicts.
    """
    proc = _git(["merge-tree", "--write-tree", "--name-only", "HEAD", branch], root)
    if proc.returncode == 0:
        return {"clean": True, "conflicts": []}
    if proc.returncode != 1:
        return None
    conflicts: list[str] = []
    for line in proc.stdout.splitlines()[1:]:
        if not line.strip():
            break
        path = _unquote_path(line.strip())
        if path and path not in conflicts:
            conflicts.append(path)
    return {"clean": False, "conflicts": conflicts}


def changed_files(base_ref: str | None, branch: str, root: Path) -> list[str]:
    """Paths ``branch`` changed since it left ``base_ref`` (the trunk), capped."""
    if not base_ref or not branch:
        return []
    out = _git_out(["diff", "--name-only", f"{base_ref}...{branch}"], root) or ""
    return [_unquote_path(line.strip()) for line in out.splitlines() if line.strip()][:LOG_CAP]


def gather_worktrees(cwd: Path) -> dict[str, Any]:
    """Build the ``worktrees`` payload: what to integrate into the trunk and what to collapse."""
    root = repo_root(cwd)
    maybe_fetch(root)
    main_branch = detect_main_branch(root)
    trunk_info = detect_trunk(root, main_branch)
    trunk = trunk_info["trunk"]
    trunk_ref = resolve_trunk_ref(trunk, root)
    branch = current_branch(root) or "HEAD"

    entries = list_worktrees(root, trunk, trunk_ref, main_branch)
    for entry in entries:
        # Both cost a git call each, so only the branches we might merge pay it.
        if entry["pending"]:
            local = f"refs/heads/{entry['branch']}"
            entry["changed_files"] = changed_files(trunk_ref, local, root)
            entry["preview"] = merge_preview(local, root)
        else:
            entry["changed_files"] = None
            entry["preview"] = None

    return {
        "main_branch": main_branch,
        "trunk": trunk,
        "trunk_configured": trunk_info["configured"],
        "branch": branch,
        "on_trunk": trunk is not None and branch == trunk,
        "clean": not dirty_paths(root),
        "on_integration_branch": branch.startswith(INTEGRATION_PREFIX),
        "integration_branches": open_integration_branches(trunk_ref, root),
        "worktrees": entries,
        "pending": [entry["branch"] for entry in entries if entry["pending"]],
        "blocked": [
            entry["branch"]
            for entry in entries
            if entry["pending"] and entry["dirty_count"] > 0
        ],
        "removable": [
            entry["path"]
            for entry in entries
            if entry["candidate"]
            and not entry["is_primary"]
            and not entry["locked"]
            and entry["dirty_count"] == 0
            and entry["merged_into_trunk"]
        ],
    }


def _path_key(path: str) -> str:
    """Spelling-insensitive key for a path: separators, trailing slash, case where the OS ignores it.

    A relative spelling (``../proj-api``) is anchored at the current working directory, the same
    directory the probe ran from, so it matches the absolute path the probe lists.
    Pure string work, no filesystem calls: the approved list is a stored list, never a re-probe.
    """
    return os.path.normcase(os.path.normpath(os.path.abspath(path)))


def removable_approved(probe: dict[str, Any], approved: list[str]) -> list[str]:
    """The paths in ``probe["removable"]`` that match an approved path, in probe order and spelling."""
    keys = {_path_key(path) for path in approved}
    return [path for path in probe.get("removable") or [] if _path_key(path) in keys]


def newly_removable(probe: dict[str, Any], approved: list[str]) -> list[str]:
    """The paths in ``probe["removable"]`` that match no approved path: a new question, not a removal."""
    keys = {_path_key(path) for path in approved}
    return [path for path in probe.get("removable") or [] if _path_key(path) not in keys]


def gather_state(cwd: Path) -> dict[str, Any]:
    """Build the full ``state`` payload, including the recommended action."""
    root = repo_root(cwd)
    fetched = maybe_fetch(root)
    main_branch = detect_main_branch(root)
    main_ref = resolve_main_ref(main_branch, root)
    branch = current_branch(root) or "HEAD"
    detached = branch == "HEAD"
    on_main = (not detached) and main_branch is not None and branch == main_branch
    trunk_info = detect_trunk(root, main_branch)
    trunk = trunk_info["trunk"]
    trunk_ref = resolve_trunk_ref(trunk, root)
    on_trunk = (not detached) and trunk is not None and branch == trunk

    dirty = dirty_paths(root)
    risky = [path for path in dirty if is_risky(path, _size_of(root, path))]
    risky_content = scan_working_tree(root, untracked_paths(root))

    upstream = _git_out(["rev-parse", "--abbrev-ref", "@{upstream}"], root)
    if upstream:
        behind, ahead = _left_right(
            ["rev-list", "--left-right", "--count", "@{upstream}...HEAD"], root
        )
    else:
        upstream, behind, ahead = None, 0, 0

    ahead_of_main = 0
    if not on_main and main_ref is not None:
        ahead_of_main = _count(["rev-list", "--count", f"{main_ref}..HEAD"], root)

    # An unconfigured trunk is main, so reuse main's numbers instead of re-asking git.
    ahead_of_trunk = 0
    if trunk == main_branch:
        ahead_of_trunk = ahead_of_main
    elif not on_trunk and trunk_ref is not None:
        ahead_of_trunk = _count(["rev-list", "--count", f"{trunk_ref}..HEAD"], root)

    main_behind_origin, main_ahead_of_origin = _origin_pair(main_branch, root)
    if trunk == main_branch:
        trunk_behind_origin, trunk_ahead_of_origin = main_behind_origin, main_ahead_of_origin
    else:
        trunk_behind_origin, trunk_ahead_of_origin = _origin_pair(trunk, root)

    have_gh = gh_available(root)
    on_feature = not on_main and not on_trunk and not detached
    pr = fetch_pr(branch, root) if (have_gh and on_feature) else None
    open_prs = fetch_open_prs(root) if have_gh else []
    release_prs = (
        [candidate for candidate in open_prs if candidate.get("base") == main_branch]
        if trunk != main_branch
        else []
    )

    worktrees = list_worktrees(root, trunk, trunk_ref, main_branch)
    # git refuses to check out a branch another work tree holds, so the trunk
    # rungs must act in that tree instead.
    trunk_entry = next(
        (
            entry
            for entry in worktrees
            if trunk is not None and entry["branch"] == trunk and not entry["is_current"]
        ),
        None,
    )
    trunk_checked_out_in = trunk_entry["path"] if trunk_entry else None
    trunk_worktree_missing = bool(trunk_entry and trunk_entry["missing"])
    trunk_worktree_dirty = (
        len(dirty_paths(Path(trunk_entry["path"])))
        if trunk_entry and not trunk_worktree_missing
        else 0
    )

    state: dict[str, Any] = {
        "branch": branch,
        "detached": detached,
        "main_branch": main_branch,
        "on_main": on_main,
        "trunk": trunk,
        "trunk_configured": trunk_info["configured"],
        "trunk_candidates": trunk_info["candidates"],
        "trunk_missing": trunk_info["missing"],
        "trunk_on_origin": trunk is not None and _ref_exists(f"refs/remotes/origin/{trunk}", root),
        "trunk_checked_out_in": trunk_checked_out_in,
        "trunk_worktree_missing": trunk_worktree_missing,
        "trunk_worktree_dirty": trunk_worktree_dirty,
        "on_trunk": on_trunk,
        "fetched": fetched,
        "dirty": dirty,
        "risky_paths": risky,
        "risky_content": risky_content,
        "upstream": upstream,
        "ahead": ahead,
        "behind": behind,
        "ahead_of_main": ahead_of_main,
        "main_ahead_of_origin": main_ahead_of_origin,
        "main_behind_origin": main_behind_origin,
        "ahead_of_trunk": ahead_of_trunk,
        "trunk_ahead_of_origin": trunk_ahead_of_origin,
        "trunk_behind_origin": trunk_behind_origin,
        "gh_available": have_gh,
        "pr": pr,
        "open_prs": open_prs,
        "release_prs": release_prs,
        "worktrees_pending": [
            {
                "branch": entry["branch"],
                "path": entry["path"],
                "dirty_count": entry["dirty_count"],
            }
            for entry in worktrees
            if entry["pending"]
        ],
    }
    state["next"] = decide(state)
    return state


def gather_vtag(cwd: Path, major: bool) -> dict[str, Any]:
    """Next release tag plus the commits that would ship in it."""
    root = repo_root(cwd)
    tags_out = _git_out(["tag", "-l", "V*"], root) or ""
    tags = [tag.strip() for tag in tags_out.splitlines() if tag.strip()]
    result = next_vtag(tags, major)
    latest = result["latest"]
    log_args = ["log", "--oneline", f"{latest}..HEAD"] if latest else ["log", "--oneline"]
    log_out = _git_out(log_args, root) or ""
    result["commits_since"] = [line for line in log_out.splitlines() if line][:LOG_CAP]
    result["head_sha"] = _git_out(["rev-parse", "--short", "HEAD"], root)
    return result


def _origin_synced(branch: str | None, root: Path) -> bool:
    """True when ``origin/<branch>`` exists and the local branch, if any, matches it."""
    if branch is None or not _ref_exists(f"refs/remotes/origin/{branch}", root):
        return False
    return _origin_pair(branch, root) == (0, 0)


def _main_commits_with_changes(main_ref: str, trunk_ref: str, root: Path) -> int:
    """Count the commits on main the trunk lacks, leaving out empty release merges.

    A release merges the trunk into main with a merge commit that only main
    holds. Such a merge adds nothing the trunk lacks when every parent is
    already in the trunk (or is itself such a merge), and its tree equals a
    trunk parent that contains every other parent. Every other commit counts:
    a hotfix, a merge whose conflict resolution changed the tree, or one that
    kept main's side and dropped the trunk's (``-s ours``).
    """
    log_out = _git_out(
        ["log", "--reverse", "--topo-order", "--format=%H %T %P", main_ref, f"^{trunk_ref}"], root
    )
    if not log_out:
        return 0
    rows = [line.split() for line in log_out.splitlines() if line.strip()]
    only_main = {row[0] for row in rows}
    in_trunk = sorted({p for row in rows for p in row[2:] if p not in only_main})
    trees: dict[str, str] = {}
    if in_trunk:
        tree_out = _git_out(["log", "--no-walk=unsorted", "--format=%H %T", *in_trunk], root) or ""
        for line in tree_out.splitlines():
            parts = line.split()
            if len(parts) == 2:
                trees[parts[0]] = parts[1]
    def _is_ancestor(older: str, newer: str) -> bool:
        return older == newer or _git(["merge-base", "--is-ancestor", older, newer], root).returncode == 0

    # an empty merge maps to the trunk commit whose content it carries
    empty: dict[str, str] = {}
    for sha, tree, *parents in rows:
        if len(parents) < 2 or not all(p in empty or p not in only_main for p in parents):
            continue
        carried = [empty.get(p, p) for p in parents]
        match = next(
            (
                p
                for p in parents
                if p not in only_main
                and trees.get(p) == tree
                and all(_is_ancestor(other, p) for other in carried)
            ),
            None,
        )
        if match is not None:
            empty[sha] = match
    return len(rows) - len(empty)


def gather_release_state(cwd: Path) -> dict[str, Any]:
    """Build the ``release-state`` payload: what merging the trunk into main would ship.

    Never raises on an unconfigured trunk or one that equals main: the payload
    then reports ``trunk == main_branch`` with nothing to release, and the
    skill refuses.
    """
    root = repo_root(cwd)
    maybe_fetch(root)
    main_branch = detect_main_branch(root)
    trunk_info = detect_trunk(root, main_branch)
    trunk = trunk_info["trunk"]
    branch = current_branch(root) or "HEAD"
    main_ref = resolve_main_ref(main_branch, root)
    trunk_ref = resolve_trunk_ref(trunk, root)

    main_ahead_of_trunk, trunk_ahead_of_main = 0, 0
    commits: list[str] = []
    if main_ref and trunk_ref and trunk != main_branch:
        _, trunk_ahead_of_main = _left_right(
            ["rev-list", "--left-right", "--count", f"{main_ref}...{trunk_ref}"], root
        )
        main_ahead_of_trunk = _main_commits_with_changes(main_ref, trunk_ref, root)
        log_out = _git_out(["log", "--oneline", f"{main_ref}..{trunk_ref}"], root) or ""
        commits = [line for line in log_out.splitlines() if line][:LOG_CAP]

    have_gh = gh_available(root)
    release_pr: dict[str, Any] | None = None
    if have_gh and trunk != main_branch:
        release_pr = next(
            (
                candidate
                for candidate in fetch_open_prs(root)
                if candidate.get("base") == main_branch
                and candidate.get("head") == trunk
                and not candidate.get("cross_repo")
            ),
            None,
        )

    # git refuses to check out a branch another work tree holds, so a linked
    # tree on main blocks the local fast-forward after the merge.
    main_elsewhere = False
    if main_branch is not None:
        for entry in parse_worktrees(_git_out(["worktree", "list", "--porcelain"], root) or ""):
            path = Path(entry["path"])
            if entry["branch"] == main_branch and not (path.is_dir() and _same_path(path, root)):
                main_elsewhere = True
                break

    return {
        "trunk": trunk,
        "trunk_configured": trunk_info["configured"],
        "main_branch": main_branch,
        "branch": branch,
        "on_trunk": branch != "HEAD" and trunk is not None and branch == trunk,
        "clean": not dirty_paths(root),
        "trunk_synced": _origin_synced(trunk, root),
        "main_synced": _origin_synced(main_branch, root),
        "main_ahead_of_trunk": main_ahead_of_trunk,
        "trunk_ahead_of_main": trunk_ahead_of_main,
        "trunk_sha": (
            _git_out(["rev-parse", "--verify", "--quiet", f"{trunk_ref}^{{commit}}"], root)
            if trunk_ref
            else None
        ),
        "commits": commits,
        "release_pr": release_pr,
        "gh_available": have_gh,
        "main_checked_out_elsewhere": main_elsewhere,
    }


PROD_TAG: str = "prod"


def _is_prod_variant(name: str) -> bool:
    return name.lower() == PROD_TAG and name != PROD_TAG


def _remote_tags(root: Path) -> dict[str, str]:
    """Tag name -> commit sha on origin, peeled through annotated tags.

    Empty when there is no origin, the listing is disabled (GITSTATE_NO_FETCH,
    since it is a network call) or ``ls-remote`` fails.
    """
    if not fetch_enabled() or not has_origin(root):
        return {}
    try:
        proc = _git(["ls-remote", "--tags", "origin"], root, timeout=FETCH_TIMEOUT)
    except GitStateError:
        return {}
    if proc.returncode != 0:
        return {}
    tags: dict[str, str] = {}
    peeled: dict[str, str] = {}
    prefix = "refs/tags/"
    for line in proc.stdout.splitlines():
        sha, _, ref = line.strip().partition("\t")
        if not sha or not ref.startswith(prefix):
            continue
        name = ref[len(prefix) :]
        if name.endswith("^{}"):
            peeled[name[: -len("^{}")]] = sha
        else:
            tags[name] = sha
    tags.update(peeled)
    return tags


def _short_sha(full_sha: str, root: Path) -> str:
    return _git_out(["rev-parse", "--short", full_sha], root) or full_sha[:7]


def prod_variants(root: Path, remote_tags: dict[str, str]) -> list[dict[str, Any]]:
    """Tags spelled like ``prod`` in another case (``Prod``, ``PROD``), local and on origin.

    Read-only: every sha is resolved here so the skill can recreate the tag as
    lowercase ``prod`` on the same commit before deleting the variant.
    ``local_full_sha`` and ``origin_full_sha`` are each side's commit (None
    where the tag is absent); ``full_sha`` is the local one, else origin's.
    On a case-insensitive filesystem git may list colliding names; they are
    reported exactly as git lists them. ``remote_tags`` is ``_remote_tags``.
    """
    local: dict[str, str] = {}
    for name in (_git_out(["tag", "-l"], root) or "").splitlines():
        name = name.strip()
        if not _is_prod_variant(name):
            continue
        sha = _git_out(["rev-parse", "--verify", "--quiet", f"refs/tags/{name}^{{commit}}"], root)
        if sha:
            local[name] = sha
    remote = {name: sha for name, sha in remote_tags.items() if _is_prod_variant(name)}

    variants: list[dict[str, Any]] = []
    for name in sorted(set(local) | set(remote)):
        full_sha = local.get(name) or remote[name]
        if name in local and name in remote:
            where = "both"
        elif name in local:
            where = "local"
        else:
            where = "origin"
        variants.append(
            {
                "name": name,
                "sha": _short_sha(full_sha, root),
                "full_sha": full_sha,
                "local_full_sha": local.get(name),
                "origin_full_sha": remote.get(name),
                "where": where,
            }
        )
    return variants


def gather_prod_state(cwd: Path, target: str = "HEAD") -> dict[str, Any]:
    """Where the ``prod`` ref sits relative to ``target`` and the default branch."""
    root = repo_root(cwd)
    maybe_fetch(root)
    remote_tags = _remote_tags(root)
    variants = prod_variants(root, remote_tags)
    origin_prod_full = remote_tags.get(PROD_TAG)
    main_branch = detect_main_branch(root)
    main_ref = resolve_main_ref(main_branch, root)
    branch = current_branch(root) or "HEAD"

    target_full = _git_out(["rev-parse", "--verify", f"{target}^{{commit}}"], root)
    if target_full is None:
        raise GitStateError(f"cannot resolve target: {target}")

    has_prod = _ref_exists("prod", root)

    main_behind_origin, main_ahead_of_origin = 0, 0
    if (
        main_branch is not None
        and _ref_exists(f"refs/remotes/origin/{main_branch}", root)
        and _ref_exists(f"refs/heads/{main_branch}", root)
    ):
        main_behind_origin, main_ahead_of_origin = _left_right(
            [
                "rev-list",
                "--left-right",
                "--count",
                f"refs/remotes/origin/{main_branch}...refs/heads/{main_branch}",
            ],
            root,
        )

    head_on_main = _is_ancestor("HEAD", main_ref, root) if main_ref else False
    target_on_main = _is_ancestor(target_full, main_ref, root) if main_ref else False

    prod_ancestor: bool | None = None
    commits_since_prod: int | None = None
    target_ancestor_of_prod: bool | None = None
    target_descendant_of_prod: bool | None = None
    if has_prod:
        prod_ancestor = _is_ancestor("prod", "HEAD", root)
        commits_since_prod = _count(["rev-list", "--count", "prod..HEAD"], root)
        target_ancestor_of_prod = _is_ancestor(target_full, "prod", root)
        target_descendant_of_prod = _is_ancestor("prod", target_full, root)

    # Peel to the commit: an annotated tag's own object id is not a commit.
    prod_full = _git_out(["rev-parse", "prod^{commit}"], root) if has_prod else None
    return {
        "prod_sha": _short_sha(prod_full, root) if prod_full else None,
        "prod_full_sha": prod_full,
        "origin_prod_sha": _short_sha(origin_prod_full, root) if origin_prod_full else None,
        "origin_prod_full_sha": origin_prod_full,
        "head_sha": _git_out(["rev-parse", "--short", "HEAD"], root),
        "target_sha": _git_out(["rev-parse", "--short", target_full], root),
        "target_full_sha": target_full,
        "on_main": main_branch is not None and branch == main_branch,
        "main_branch": main_branch,
        "clean": not dirty_paths(root),
        "main_synced": main_ahead_of_origin == 0 and main_behind_origin == 0,
        "prod_is_ancestor_of_head": prod_ancestor,
        "commits_since_prod": commits_since_prod,
        "head_is_on_main_history": head_on_main,
        "target_is_on_main_history": target_on_main,
        "target_is_ancestor_of_prod": target_ancestor_of_prod,
        "target_is_descendant_of_prod": target_descendant_of_prod,
        "prod_variants": variants,
    }


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    """Build the subcommand parser."""
    parser = argparse.ArgumentParser(
        prog="gitstate.py", description="Deterministic git state probe for the /roadgit skill."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    state = subparsers.add_parser("state", help="working tree, branch, PR state and next action")
    worktrees = subparsers.add_parser(
        "worktrees", help="linked worktrees, pending branches and previews"
    )
    worktrees.add_argument(
        "--approved",
        nargs="+",
        default=None,
        metavar="PATH",
        help="paths a removal question named; adds approved_removal.remove and .new",
    )
    subparsers.add_parser("release-state", help="what merging the trunk into main would ship")
    vtag = subparsers.add_parser("vtag-next", help="next V<major>.<minor> release tag")
    vtag.add_argument("--major", action="store_true", help="bump the major version")
    prod = subparsers.add_parser("prod-state", help="position of the prod ref")
    prod.add_argument("--target", default="HEAD", help="commit or ref to compare against prod")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Entry point: emit one JSON object on stdout, exit 1 on failure."""
    args = build_parser().parse_args(argv)
    cwd = Path.cwd()
    try:
        if args.command == "state":
            payload: dict[str, Any] = gather_state(cwd)
        elif args.command == "worktrees":
            payload = gather_worktrees(cwd)
            if args.approved is not None:
                payload["approved_removal"] = {
                    "remove": removable_approved(payload, args.approved),
                    "new": newly_removable(payload, args.approved),
                }
        elif args.command == "release-state":
            payload = gather_release_state(cwd)
        elif args.command == "vtag-next":
            payload = gather_vtag(cwd, bool(args.major))
        else:
            payload = gather_prod_state(cwd, args.target)
    except GitStateError as exc:
        print(json.dumps({"error": str(exc)}, indent=2))
        return 1
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
