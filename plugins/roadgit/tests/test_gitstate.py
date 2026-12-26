"""Tests for the /roadgit skill state probe."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "gitstate.py"
sys.path.insert(0, str(SCRIPT.parent))

import gitstate  # noqa: E402
from gitstate import (  # noqa: E402
    _unquote_path,
    added_lines_by_path,
    build_parser,
    decide,
    dirty_paths,
    gather_prod_state,
    gather_release_state,
    gather_state,
    gather_worktrees,
    is_risky,
    newly_removable,
    next_vtag,
    normalise_pr,
    parse_worktrees,
    removable_approved,
    scan_secrets,
    select_pr,
)

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git is not on PATH")

# Synthetic credentials, assembled at runtime so no literal token appears in the
# source. None of these match a real key.
FAKE_ANTHROPIC = "sk-ant-" + "A" * 30
FAKE_AWS = "AKIA" + "Q" * 16
FAKE_GITHUB = "ghp_" + "b" * 36
FAKE_PRIVATE_KEY = "-----BEGIN " + "RSA PRIVATE KEY" + "-----"
FAKE_OPENSSH_KEY = "-----BEGIN " + "OPENSSH PRIVATE KEY" + "-----"


# --------------------------------------------------------------------------
# builders
# --------------------------------------------------------------------------


# Each trunk key and the main key it mirrors when the trunk is main.
TRUNK_MIRRORS: tuple[tuple[str, str, Any], ...] = (
    ("on_trunk", "on_main", False),
    ("ahead_of_trunk", "ahead_of_main", 0),
    ("trunk_ahead_of_origin", "main_ahead_of_origin", 0),
    ("trunk_behind_origin", "main_behind_origin", 0),
)


def base_state(**overrides: Any) -> dict[str, Any]:
    """A clean feature branch fully in sync; overrides steer it into each rule.

    Unless overridden, the trunk is the main branch and every trunk key copies
    its main counterpart: an unconfigured trunk behaves exactly as main did.
    """
    state: dict[str, Any] = {
        "branch": "feature/x",
        "detached": False,
        "main_branch": "main",
        "on_main": False,
        "fetched": True,
        "dirty": [],
        "risky_paths": [],
        "risky_content": [],
        "upstream": "origin/feature/x",
        "ahead": 0,
        "behind": 0,
        "ahead_of_main": 0,
        "main_ahead_of_origin": 0,
        "main_behind_origin": 0,
        "gh_available": True,
        "pr": None,
        "open_prs": [],
        "worktrees_pending": [],
        "trunk_configured": False,
        "trunk_candidates": [],
        "trunk_missing": False,
        "trunk_on_origin": True,
        "trunk_checked_out_in": None,
        "trunk_worktree_missing": False,
        "trunk_worktree_dirty": 0,
        "release_prs": [],
    }
    state.update(overrides)
    state.setdefault("trunk", state["main_branch"])
    mirrors_main = state["trunk"] == state["main_branch"]
    for key, main_key, default in TRUNK_MIRRORS:
        if key not in state:
            state[key] = state[main_key] if mirrors_main else default
    return state


def trunk_state(**overrides: Any) -> dict[str, Any]:
    """``base_state`` in a repo whose configured trunk is ``dev``."""
    settings: dict[str, Any] = {"trunk": "dev", "trunk_configured": True}
    settings.update(overrides)
    return base_state(**settings)


def make_pr(**overrides: Any) -> dict[str, Any]:
    """A green, mergeable open pull request."""
    pr: dict[str, Any] = {
        "number": 7,
        "url": "https://github.com/acme/repo/pull/7",
        "state": "OPEN",
        "merged_at": None,
        "mergeable": "MERGEABLE",
        "merge_state_status": "CLEAN",
        "checks": {"total": 1, "failing": [], "pending": []},
        "base": "main",
        "head": "feature/x",
    }
    pr.update(overrides)
    return pr


def raw_pr(rollup: list[dict[str, Any]], **overrides: Any) -> dict[str, Any]:
    """A raw ``gh pr list`` record."""
    raw: dict[str, Any] = {
        "number": 12,
        "url": "https://github.com/acme/repo/pull/12",
        "state": "OPEN",
        "mergedAt": None,
        "mergeable": "MERGEABLE",
        "mergeStateStatus": "CLEAN",
        "statusCheckRollup": rollup,
        "baseRefName": "main",
    }
    raw.update(overrides)
    return raw


# --------------------------------------------------------------------------
# decide() -- one test per rule, in rule order
# --------------------------------------------------------------------------


def test_rule_01_risky_paths() -> None:
    result = decide(base_state(dirty=[".env"], risky_paths=[".env"]))
    assert result["action"] == "flag_risky_files"
    assert ".env" in result["reason"]
    assert result["needs_confirm"] is False


def test_rule_01_risky_content_alone() -> None:
    state = base_state(dirty=["app.py"], risky_content=["app.py: aws access key id"])
    result = decide(state)
    assert result["action"] == "flag_risky_files"
    assert "aws access key id" in result["reason"]


def test_rule_01_reason_names_both_kinds() -> None:
    state = base_state(
        dirty=[".env", "app.py"],
        risky_paths=[".env"],
        risky_content=["app.py: github personal access token"],
    )
    reason = decide(state)["reason"]
    assert ".env" in reason
    assert "app.py: github personal access token" in reason


def test_rule_02_detached_head() -> None:
    assert decide(base_state(branch="HEAD", detached=True))["action"] == "flag_detached"


def test_rule_02b_no_main_branch() -> None:
    result = decide(base_state(main_branch=None))
    assert result["action"] == "flag_no_main"
    assert result["needs_confirm"] is False


def test_rule_02b_no_main_outranks_dirty() -> None:
    state = base_state(main_branch=None, dirty=["a.py"])
    assert decide(state)["action"] == "flag_no_main"


def test_rule_02b_detached_outranks_no_main() -> None:
    state = base_state(main_branch=None, branch="HEAD", detached=True)
    assert decide(state)["action"] == "flag_detached"


def test_rule_03_dirty_on_main() -> None:
    state = base_state(branch="main", on_main=True, dirty=["a.py"])
    assert decide(state)["action"] == "branch_then_commit"


def test_rule_04_dirty_on_branch() -> None:
    assert decide(base_state(dirty=["a.py"]))["action"] == "commit_push"


def test_rule_05_push_without_upstream() -> None:
    assert decide(base_state(upstream=None))["action"] == "push"


def test_rule_05_push_when_ahead() -> None:
    assert decide(base_state(ahead=2))["action"] == "push"


def test_rule_06_behind_upstream() -> None:
    assert decide(base_state(behind=3))["action"] == "flag_diverged"


def test_rule_07_open_pr_when_none_exists() -> None:
    assert decide(base_state(ahead_of_main=2))["action"] == "open_pr"


def test_rule_07_closed_pr_reopens() -> None:
    state = base_state(ahead_of_main=2, pr=make_pr(state="CLOSED"))
    assert decide(state)["action"] == "open_pr"


def test_rule_07_no_gh_cli() -> None:
    state = base_state(ahead_of_main=2, gh_available=False)
    assert decide(state)["action"] == "flag_no_gh"


def test_rule_08_pr_not_ready_failing_check() -> None:
    pr = make_pr(checks={"total": 2, "failing": ["build"], "pending": []})
    assert decide(base_state(ahead_of_main=1, pr=pr))["action"] == "flag_pr_not_ready"


def test_rule_08_pr_not_ready_conflicting() -> None:
    pr = make_pr(mergeable="CONFLICTING", merge_state_status="DIRTY")
    assert decide(base_state(ahead_of_main=1, pr=pr))["action"] == "flag_pr_not_ready"


def test_rule_08_unknown_mergeability_is_transient() -> None:
    pr = make_pr(merge_state_status="UNKNOWN")
    result = decide(base_state(ahead_of_main=1, pr=pr))
    assert result["action"] == "flag_pr_not_ready"
    assert result["reason"].startswith("GitHub is still computing mergeability")


def test_rule_08_missing_mergeability_is_transient() -> None:
    pr = make_pr(merge_state_status=None)
    result = decide(base_state(ahead_of_main=1, pr=pr))
    assert result["action"] == "flag_pr_not_ready"
    assert "still computing" in result["reason"]


def test_rule_08_blocked_uses_the_generic_reason() -> None:
    pr = make_pr(merge_state_status="BLOCKED")
    result = decide(base_state(ahead_of_main=1, pr=pr))
    assert result["action"] == "flag_pr_not_ready"
    assert "still computing" not in result["reason"]


def test_rule_09_ask_merge_needs_confirm() -> None:
    result = decide(base_state(ahead_of_main=1, pr=make_pr()))
    assert result["action"] == "ask_merge"
    assert result["needs_confirm"] is True


def test_rule_10_ff_trunk() -> None:
    state = base_state(branch="main", on_main=True, main_behind_origin=2)
    assert decide(state)["action"] == "ff_trunk"


def test_rule_11_push_trunk() -> None:
    state = base_state(branch="main", on_main=True, main_ahead_of_origin=1)
    assert decide(state)["action"] == "push_trunk"


def test_rule_12_trunk_diverged() -> None:
    state = base_state(
        branch="main", on_main=True, main_ahead_of_origin=1, main_behind_origin=2
    )
    assert decide(state)["action"] == "flag_trunk_diverged"


def test_rule_13_switch_trunk_after_merge() -> None:
    pr = make_pr(state="MERGED", merged_at="2026-09-01T10:00:00Z")
    assert decide(base_state(pr=pr))["action"] == "switch_trunk"


def test_rule_14_new_work_after_merged_pr() -> None:
    pr = make_pr(state="MERGED", merged_at="2026-09-01T10:00:00Z")
    assert decide(base_state(pr=pr, ahead_of_main=3))["action"] == "open_pr"


def test_rule_16_open_pr_elsewhere_asks_merge_from_main() -> None:
    other = make_pr(number=3, head="feature/search-api")
    state = base_state(branch="main", on_main=True, open_prs=[other])
    result = decide(state)
    assert result["action"] == "ask_merge"
    assert result["needs_confirm"] is True
    assert result["target"] == {
        "number": 3,
        "head": "feature/search-api",
        "url": other["url"],
        "base": "main",
    }


def test_rule_16_open_pr_elsewhere_not_ready_flags() -> None:
    other = make_pr(number=3, head="feature/search-api", merge_state_status="DIRTY")
    result = decide(base_state(branch="main", on_main=True, open_prs=[other]))
    assert result["action"] == "flag_pr_not_ready"
    assert "#3 (feature/search-api)" in result["reason"]


def test_rule_16_multiple_open_prs_flag() -> None:
    prs = [make_pr(number=3, head="feature/a"), make_pr(number=4, head="feature/b")]
    result = decide(base_state(branch="main", on_main=True, open_prs=prs))
    assert result["action"] == "flag_multiple_prs"
    assert "#3 (feature/a)" in result["reason"] and "#4 (feature/b)" in result["reason"]


def test_own_open_pr_beats_other_open_prs() -> None:
    own = make_pr(number=7, head="feature/x")
    other = make_pr(number=3, head="feature/other")
    result = decide(base_state(ahead_of_main=1, pr=own, open_prs=[other, own]))
    assert result["action"] == "ask_merge"
    assert result["target"]["number"] == 7


def test_single_fork_pr_is_named_in_clean_never_merged() -> None:
    """A stranger's green PR from a fork is never merged, even with no CI, and never blocks."""
    no_checks = {"total": 0, "failing": [], "pending": []}
    fork = make_pr(number=5, head="feature/x", cross_repo=True, checks=no_checks)
    result = decide(base_state(branch="main", on_main=True, open_prs=[fork]))
    assert result["action"] == "clean"
    assert "Pull request #5 (feature/x) is open from a fork" in result["reason"]
    assert "never merges it" in result["reason"] and "on GitHub" in result["reason"]


def test_fork_pr_beside_one_own_pr_asks_merge_for_the_own_one() -> None:
    fork = make_pr(number=5, head="feature/x", cross_repo=True)
    own = make_pr(number=3, head="feature/a")
    result = decide(base_state(branch="main", on_main=True, open_prs=[fork, own]))
    assert result["action"] == "ask_merge"
    assert result["target"]["number"] == 3


def test_fork_pr_beside_two_own_prs_lists_only_the_own_ones() -> None:
    prs = [
        make_pr(number=3, head="feature/a"),
        make_pr(number=4, head="feature/b"),
        make_pr(number=5, head="feature/c", cross_repo=True),
    ]
    result = decide(base_state(branch="main", on_main=True, open_prs=prs))
    assert result["action"] == "flag_multiple_prs"
    assert "#3 (feature/a), #4 (feature/b)." in result["reason"]
    assert "#5" not in result["reason"]


def test_fork_pr_into_main_is_not_named_as_a_release() -> None:
    fork = make_pr(number=5, head="dev", base="main", cross_repo=True)
    state = trunk_state(branch="dev", on_trunk=True, open_prs=[fork], release_prs=[fork])
    result = decide(state)
    assert result["action"] == "clean"
    assert "Release PR" not in result["reason"] and "from a fork" in result["reason"]


def test_fork_pr_as_own_pr_flags_even_when_not_ready() -> None:
    """The second lock: a fork's PR that reaches _merge_readiness is flagged, never ask_merge."""
    fork = make_pr(cross_repo=True, merge_state_status="DIRTY")
    result = decide(base_state(ahead_of_main=1, pr=fork))
    assert result["action"] == "flag_fork_pr"
    assert result["needs_confirm"] is False and result["target"]["number"] == 7
    assert "never merges a fork's pull request" in result["reason"]


def test_ff_trunk_beats_open_pr_elsewhere() -> None:
    other = make_pr(number=3, head="feature/other")
    state = base_state(branch="main", on_main=True, main_behind_origin=2, open_prs=[other])
    assert decide(state)["action"] == "ff_trunk"


def test_ask_merge_carries_target_for_own_pr() -> None:
    result = decide(base_state(ahead_of_main=1, pr=make_pr()))
    assert result["action"] == "ask_merge"
    assert result["target"]["number"] == 7


def test_ask_merge_target_carries_the_base() -> None:
    result = decide(trunk_state(ahead_of_trunk=1, pr=make_pr(base="dev")))
    assert result["action"] == "ask_merge"
    assert result["target"]["base"] == "dev"


def test_rule_15_clean() -> None:
    result = decide(base_state())
    assert result["action"] == "clean"
    assert result["needs_confirm"] is False


# --------------------------------------------------------------------------
# decide() -- ordering
# --------------------------------------------------------------------------


def test_risky_beats_dirty_on_main() -> None:
    state = base_state(branch="main", on_main=True, dirty=["a.py", ".env"], risky_paths=[".env"])
    assert decide(state)["action"] == "flag_risky_files"


def test_dirty_beats_push() -> None:
    assert decide(base_state(dirty=["a.py"], ahead=3))["action"] == "commit_push"


def test_pr_not_ready_beats_ask_merge() -> None:
    pr = make_pr(checks={"total": 1, "failing": [], "pending": ["lint"]})
    assert decide(base_state(ahead_of_main=1, pr=pr))["action"] == "flag_pr_not_ready"


def test_ff_trunk_beats_switch_trunk() -> None:
    pr = make_pr(state="MERGED", merged_at="2026-09-01T10:00:00Z")
    assert decide(base_state(pr=pr, main_behind_origin=1))["action"] == "ff_trunk"


# --------------------------------------------------------------------------
# decide() -- configured trunk
# --------------------------------------------------------------------------


def test_trunk_missing_flags() -> None:
    result = decide(trunk_state(trunk="nope", trunk_missing=True))
    assert result["action"] == "flag_trunk_missing"
    assert "nope" in result["reason"]
    assert result["needs_confirm"] is False


def test_trunk_unset_names_the_config_command() -> None:
    result = decide(base_state(trunk_candidates=["dev", "develop"]))
    assert result["action"] == "flag_trunk_unset"
    assert "git config roadmap.trunk dev" in result["reason"]
    assert "git config roadmap.trunk main" in result["reason"]
    assert "develop" in result["reason"]


def test_configured_trunk_never_flags_unset() -> None:
    state = base_state(trunk_configured=True, trunk_candidates=["dev"])
    assert decide(state)["action"] == "clean"


def test_trunk_explicitly_main_behaves_as_main() -> None:
    state = base_state(trunk="main", trunk_configured=True, ahead_of_main=2)
    assert decide(state)["action"] == "open_pr"


def test_dirty_on_trunk_branches_first() -> None:
    result = decide(trunk_state(branch="dev", on_trunk=True, dirty=["a.py"]))
    assert result["action"] == "branch_then_commit"
    assert "dev" in result["reason"]


def test_dirty_on_main_in_a_trunk_repo_branches_first() -> None:
    result = decide(trunk_state(branch="main", on_main=True, dirty=["a.py"]))
    assert result["action"] == "branch_then_commit"
    assert "main" in result["reason"]


def test_open_pr_measures_against_the_trunk() -> None:
    assert decide(trunk_state(ahead_of_main=5, ahead_of_trunk=0))["action"] == "clean"
    assert decide(trunk_state(ahead_of_main=5, ahead_of_trunk=2))["action"] == "open_pr"


def test_pr_wrong_base_proposes_retarget() -> None:
    pr = make_pr(base="main")
    result = decide(trunk_state(ahead_of_trunk=1, pr=pr))
    assert result["action"] == "flag_pr_wrong_base"
    assert "gh pr edit 7 --base dev" in result["reason"]
    assert result["needs_confirm"] is False
    assert result["target"] == {
        "number": 7,
        "head": "feature/x",
        "url": pr["url"],
        "base": "main",
    }


def test_pr_into_trunk_asks_merge() -> None:
    result = decide(trunk_state(ahead_of_trunk=1, pr=make_pr(base="dev")))
    assert result["action"] == "ask_merge"


def test_ask_slice_pr_lists_pending_branches() -> None:
    state = trunk_state(
        ahead_of_trunk=1, worktrees_pending=pending_worktrees("feature/b", "feature/c")
    )
    result = decide(state)
    assert result["action"] == "ask_slice_pr"
    assert result["needs_confirm"] is True
    assert result["target"] == {"branch": "feature/x", "pending": ["feature/b", "feature/c"]}
    assert "feature/b" in result["reason"] and "feature/c" in result["reason"]


def test_ask_slice_pr_after_a_closed_pr() -> None:
    state = trunk_state(
        ahead_of_trunk=1,
        pr=make_pr(state="CLOSED", base="dev"),
        worktrees_pending=pending_worktrees("feature/b"),
    )
    assert decide(state)["action"] == "ask_slice_pr"


def test_gh_available_asks_about_github_com_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bad login on another host makes a plain `gh auth status` exit 1; github.com is fine."""
    monkeypatch.delenv("GITSTATE_NO_GH", raising=False)
    calls: list[list[str]] = []

    def fake(args: list[str], cwd: Path, timeout: int = 30) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        code = 0 if args == ["gh", "auth", "status", "--hostname", "github.com"] else 1
        return subprocess.CompletedProcess(args, code, "", "")

    monkeypatch.setattr(gitstate, "_run", fake)
    assert gitstate.gh_available(tmp_path) is True
    assert calls == [["gh", "auth", "status", "--hostname", "github.com"]]


def test_ask_slice_pr_asks_before_checking_gh() -> None:
    state = trunk_state(
        ahead_of_trunk=1, gh_available=False, worktrees_pending=pending_worktrees("feature/b")
    )
    assert decide(state)["action"] == "ask_slice_pr"


def test_ask_slice_pr_also_applies_without_a_trunk() -> None:
    state = base_state(ahead_of_main=1, worktrees_pending=pending_worktrees("feature/b"))
    assert decide(state)["action"] == "ask_slice_pr"


def test_ff_trunk_uses_the_trunk_pair() -> None:
    on_dev = {"branch": "dev", "on_trunk": True}
    assert decide(trunk_state(**on_dev, main_behind_origin=3))["action"] == "clean"
    result = decide(trunk_state(**on_dev, trunk_behind_origin=2))
    assert result["action"] == "ff_trunk"
    assert "dev" in result["reason"]


def test_push_trunk_and_trunk_diverged_in_a_trunk_repo() -> None:
    on_dev = {"branch": "dev", "on_trunk": True}
    assert decide(trunk_state(**on_dev, trunk_ahead_of_origin=1))["action"] == "push_trunk"
    state = trunk_state(**on_dev, trunk_ahead_of_origin=1, trunk_behind_origin=1)
    assert decide(state)["action"] == "flag_trunk_diverged"


def test_switch_trunk_after_merge_in_a_trunk_repo() -> None:
    pr = make_pr(state="MERGED", merged_at="2026-09-01T10:00:00Z", base="dev")
    result = decide(trunk_state(pr=pr, ahead_of_main=4))
    assert result["action"] == "switch_trunk"
    assert result["trunk"] == "dev"


def test_switch_trunk_from_main_in_a_trunk_repo() -> None:
    result = decide(trunk_state(branch="main", on_main=True))
    assert result["action"] == "switch_trunk"
    assert "main is the release branch; dev is the trunk." in result["reason"]


def test_follow_trunk_from_main_when_a_worktree_holds_the_trunk() -> None:
    result = decide(trunk_state(branch="main", on_main=True, trunk_checked_out_in="/wt/dev"))
    assert result["action"] == "follow_trunk"
    assert result["target"] == {"path": "/wt/dev", "dirty_count": 0}
    assert result["needs_confirm"] is False
    assert result["trunk"] == "dev"
    assert result["reason"] == "dev is checked out in /wt/dev; the ladder continues there."


def test_follow_trunk_names_the_uncommitted_files_in_home() -> None:
    state = trunk_state(
        branch="main", on_main=True, trunk_checked_out_in="/wt/dev", trunk_worktree_dirty=2
    )
    result = decide(state)
    assert result["action"] == "follow_trunk"
    assert result["target"] == {"path": "/wt/dev", "dirty_count": 2}
    assert result["reason"] == (
        "dev is checked out in /wt/dev (2 uncommitted); the ladder continues there."
    )


@pytest.mark.parametrize("overrides", [{}, {"trunk_behind_origin": 1}])
def test_missing_trunk_worktree_is_flagged(overrides: dict[str, Any]) -> None:
    state = trunk_state(
        branch="main",
        on_main=True,
        trunk_checked_out_in="/wt/dev",
        trunk_worktree_missing=True,
        **overrides,
    )
    result = decide(state)
    assert result["action"] == "flag_trunk_worktree_missing"
    assert result["target"] == {"path": "/wt/dev"}
    assert "registered but missing" in result["reason"]
    assert "git worktree prune" in result["reason"]


def test_follow_trunk_after_merge_when_a_worktree_holds_the_trunk() -> None:
    pr = make_pr(state="MERGED", merged_at="2026-09-01T10:00:00Z", base="dev")
    result = decide(trunk_state(pr=pr, ahead_of_main=4, trunk_checked_out_in="/wt/dev"))
    assert result["action"] == "follow_trunk"
    assert result["target"] == {"path": "/wt/dev", "dirty_count": 0}


def test_plain_repo_never_follows_main_into_another_worktree() -> None:
    pr = make_pr(state="MERGED", merged_at="2026-09-01T10:00:00Z")
    state = base_state(pr=pr, trunk_checked_out_in="/wt/main", trunk_worktree_dirty=3)
    result = decide(state)
    assert result["action"] == "switch_trunk"
    assert result["trunk"] == "main"
    assert "target" not in result


def test_main_without_a_trunk_does_not_switch() -> None:
    assert decide(base_state(branch="main", on_main=True))["action"] == "clean"


def test_open_pr_into_trunk_elsewhere_asks_merge() -> None:
    other = make_pr(number=3, head="feature/a", base="dev")
    result = decide(trunk_state(branch="dev", on_trunk=True, open_prs=[other]))
    assert result["action"] == "ask_merge"
    assert result["target"]["number"] == 3


def test_release_pr_is_never_merged_by_the_ladder() -> None:
    release = make_pr(number=9, head="dev", base="main")
    state = trunk_state(branch="dev", on_trunk=True, open_prs=[release], release_prs=[release])
    result = decide(state)
    assert result["action"] == "clean"
    assert "Release PR #9 (dev) is open; /roadgit:release." in result["reason"]


def test_release_pr_does_not_count_toward_multiple_prs() -> None:
    release = make_pr(number=9, head="dev", base="main")
    other = make_pr(number=3, head="feature/a", base="dev")
    state = trunk_state(
        branch="dev", on_trunk=True, open_prs=[release, other], release_prs=[release]
    )
    result = decide(state)
    assert result["action"] == "ask_merge"
    assert result["target"]["number"] == 3


def test_stacked_pr_in_an_unconfigured_repo_asks_merge() -> None:
    """Regression: a PR onto another feature branch is not a wrong base without a trunk."""
    pr = make_pr(base="feature/a")
    result = decide(base_state(ahead_of_main=1, pr=pr))
    assert result["action"] == "ask_merge"
    assert result["target"]["base"] == "feature/a"


def test_stacked_pr_in_a_trunk_repo_asks_merge() -> None:
    result = decide(trunk_state(ahead_of_trunk=1, pr=make_pr(base="feature/a")))
    assert result["action"] == "ask_merge"


def test_stacked_pr_elsewhere_in_a_trunk_repo_asks_merge() -> None:
    other = make_pr(number=3, head="feature/b", base="feature/a")
    result = decide(trunk_state(branch="dev", on_trunk=True, open_prs=[other]))
    assert result["action"] == "ask_merge"
    assert result["target"]["number"] == 3


def test_open_pr_into_main_elsewhere_counts_without_a_trunk() -> None:
    prs = [make_pr(number=3, head="feature/a"), make_pr(number=4, head="feature/b")]
    result = decide(base_state(branch="main", on_main=True, open_prs=prs))
    assert result["action"] == "flag_multiple_prs"


def test_ff_main_in_a_trunk_repo() -> None:
    result = decide(trunk_state(branch="main", on_main=True, main_behind_origin=2))
    assert result["action"] == "ff_main"
    assert result["reason"] == "main is behind origin; fast-forward it (release branch, pull only)."
    assert result["needs_confirm"] is False
    assert result["trunk"] == "dev"


def test_ff_main_only_on_main() -> None:
    assert decide(trunk_state(main_behind_origin=2))["action"] == "clean"
    on_dev = trunk_state(branch="dev", on_trunk=True, main_behind_origin=2)
    assert decide(on_dev)["action"] == "clean"


def test_main_behind_without_a_trunk_is_ff_trunk() -> None:
    state = base_state(branch="main", on_main=True, main_behind_origin=2)
    assert decide(state)["action"] == "ff_trunk"


def test_flag_main_ahead_in_a_trunk_repo() -> None:
    result = decide(trunk_state(branch="main", on_main=True, main_ahead_of_origin=1))
    assert result["action"] == "flag_main_ahead"
    assert "/roadgit:release" in result["reason"]
    assert result["needs_confirm"] is False


def test_flag_main_ahead_covers_a_diverged_main() -> None:
    state = trunk_state(
        branch="main", on_main=True, main_ahead_of_origin=1, main_behind_origin=2
    )
    assert decide(state)["action"] == "flag_main_ahead"


def test_flag_trunk_unpushed_proposes_the_push() -> None:
    result = decide(trunk_state(trunk_on_origin=False))
    assert result["action"] == "flag_trunk_unpushed"
    assert "git push -u origin dev" in result["reason"]
    assert result["needs_confirm"] is False


def test_trunk_unpushed_never_fires_when_the_trunk_is_main() -> None:
    state = base_state(trunk="main", trunk_configured=True, trunk_on_origin=False)
    assert decide(state)["action"] == "clean"
    assert decide(base_state(trunk_on_origin=False))["action"] == "clean"


# --------------------------------------------------------------------------
# decide() -- configured trunk ordering
# --------------------------------------------------------------------------


def test_trunk_unset_beats_commit_push() -> None:
    state = base_state(dirty=["a.py"], trunk_candidates=["dev"])
    assert decide(state)["action"] == "flag_trunk_unset"


def test_trunk_missing_beats_trunk_unset() -> None:
    state = trunk_state(trunk_missing=True, trunk_configured=False, trunk_candidates=["dev"])
    assert decide(state)["action"] == "flag_trunk_missing"


def test_no_main_beats_trunk_missing() -> None:
    state = trunk_state(main_branch=None, trunk_missing=True)
    assert decide(state)["action"] == "flag_no_main"


def test_ask_slice_pr_beats_open_pr() -> None:
    assert decide(trunk_state(ahead_of_trunk=1))["action"] == "open_pr"
    state = trunk_state(ahead_of_trunk=1, worktrees_pending=pending_worktrees("feature/b"))
    assert decide(state)["action"] == "ask_slice_pr"


def test_pr_wrong_base_beats_ask_merge() -> None:
    state = trunk_state(ahead_of_trunk=1, pr=make_pr(base="main"))
    assert decide(state)["action"] == "flag_pr_wrong_base"


def test_ff_trunk_beats_switch_trunk_from_main() -> None:
    state = trunk_state(branch="main", on_main=True, trunk_behind_origin=1)
    assert decide(state)["action"] == "ff_trunk"


def test_switch_trunk_from_main_beats_pending_worktrees() -> None:
    state = trunk_state(
        branch="main",
        on_main=True,
        worktrees_pending=pending_worktrees("feature/a", "feature/b"),
    )
    assert decide(state)["action"] == "switch_trunk"


def test_ff_trunk_beats_ff_main() -> None:
    state = trunk_state(branch="main", on_main=True, trunk_behind_origin=1, main_behind_origin=1)
    assert decide(state)["action"] == "ff_trunk"


def test_dirty_main_branches_before_ff_main() -> None:
    state = trunk_state(branch="main", on_main=True, dirty=["a.py"], main_behind_origin=1)
    assert decide(state)["action"] == "branch_then_commit"


def test_flag_main_ahead_beats_ff_main_and_switch_trunk() -> None:
    state = trunk_state(branch="main", on_main=True, main_ahead_of_origin=1)
    assert decide(state)["action"] == "flag_main_ahead"
    assert decide(trunk_state(branch="main", on_main=True))["action"] == "switch_trunk"


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"main_behind_origin": 1}, "ff_main"),
        ({"trunk_behind_origin": 1}, "ff_trunk"),
        ({"main_ahead_of_origin": 1}, "flag_main_ahead"),
        ({"dirty": ["a.py"]}, "branch_then_commit"),
    ],
)
def test_earlier_rungs_beat_follow_trunk_from_main(
    overrides: dict[str, Any], expected: str
) -> None:
    state = trunk_state(branch="main", on_main=True, trunk_checked_out_in="/wt/dev", **overrides)
    assert decide(state)["action"] == expected


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"dirty": ["a.py"]}, "commit_push"),
        ({"ahead": 1}, "push"),
        ({"upstream": None}, "push"),
        ({"behind": 1}, "flag_diverged"),
        ({"trunk_ahead_of_origin": 1}, "push_trunk"),
    ],
)
def test_own_work_on_a_merged_feature_branch_beats_follow_trunk(
    overrides: dict[str, Any], expected: str
) -> None:
    pr = make_pr(state="MERGED", merged_at="2026-09-01T10:00:00Z", base="dev")
    held = trunk_state(pr=pr, trunk_checked_out_in="/wt/dev")
    assert decide(held)["action"] == "follow_trunk"
    assert decide(trunk_state(pr=pr, trunk_checked_out_in="/wt/dev", **overrides))["action"] == (
        expected
    )


def test_trunk_unpushed_sits_between_trunk_unset_and_branch_then_commit() -> None:
    missing = trunk_state(trunk_missing=True, trunk_on_origin=False)
    assert decide(missing)["action"] == "flag_trunk_missing"
    # Unset and unpushed cannot both hold (one needs the key, the other not),
    # so an unset trunk with dev-like candidates still asks for the setting.
    unset = base_state(trunk_candidates=["dev"], trunk_on_origin=False)
    assert decide(unset)["action"] == "flag_trunk_unset"
    dirty_dev = trunk_state(branch="dev", on_trunk=True, dirty=["a.py"], trunk_on_origin=False)
    assert decide(dirty_dev)["action"] == "flag_trunk_unpushed"


@pytest.mark.parametrize(
    "state",
    [
        trunk_state(dirty=[".env"], risky_paths=[".env"]),
        trunk_state(trunk_missing=True),
        trunk_state(dirty=["a.py"]),
        trunk_state(ahead=1),
        trunk_state(ahead_of_trunk=1),
        trunk_state(ahead_of_trunk=1, pr=make_pr(base="main")),
        trunk_state(
            ahead_of_trunk=1,
            worktrees_pending=[{"branch": "feature/b", "path": "/wt/b", "dirty_count": 0}],
        ),
        trunk_state(branch="dev", on_trunk=True, trunk_behind_origin=1),
        trunk_state(branch="main", on_main=True),
        trunk_state(branch="main", on_main=True, main_behind_origin=1),
        trunk_state(branch="main", on_main=True, main_ahead_of_origin=1),
        trunk_state(trunk_on_origin=False),
        trunk_state(),
    ],
)
def test_every_action_carries_the_trunk(state: dict[str, Any]) -> None:
    assert decide(state)["trunk"] == "dev"


def test_action_trunk_defaults_to_main() -> None:
    assert decide(base_state())["trunk"] == "main"


# --------------------------------------------------------------------------
# next_vtag()
# --------------------------------------------------------------------------


def test_next_vtag_no_tags() -> None:
    assert next_vtag([]) == {"latest": None, "proposed": "V1.0"}


def test_next_vtag_no_tags_ignores_major() -> None:
    assert next_vtag([], major=True) == {"latest": None, "proposed": "V1.0"}


def test_next_vtag_single_tag() -> None:
    assert next_vtag(["V1.3"]) == {"latest": "V1.3", "proposed": "V1.4"}


def test_next_vtag_single_tag_major() -> None:
    assert next_vtag(["V1.3"], major=True) == {"latest": "V1.3", "proposed": "V2.0"}


def test_next_vtag_unsorted_list() -> None:
    tags = ["V1.9", "V1.10", "V2.0", "v0.1", "prod", "V0.3"]
    assert next_vtag(tags) == {"latest": "V2.0", "proposed": "V2.1"}
    assert next_vtag(tags, major=True) == {"latest": "V2.0", "proposed": "V3.0"}


def test_next_vtag_ignores_non_matching_tags() -> None:
    assert next_vtag(["v1.5", "prod", "V1.2.3", "release-V9.9"])["latest"] is None


def test_next_vtag_numeric_not_lexical() -> None:
    assert next_vtag(["V1.9", "V1.10"])["latest"] == "V1.10"


# --------------------------------------------------------------------------
# is_risky()
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path,size,expected",
    [
        (".env", 20, True),
        (".env.local", 20, True),
        ("config/.env.production", 20, True),
        (".env.example", 20, False),
        (".env.template", 20, False),
        ("keys/id.pem", 100, True),
        ("data/x.duckdb", 100, True),
        ("data/x.parquet", 100, True),
        ("data/x.duckdb.wal", 100, True),
        ("data/app.sqlite", 100, True),
        ("data/app.sqlite3", 100, True),
        ("data/app.db", 100, True),
        ("data/small.csv", 100, False),
        ("data/big.csv", 6 * 1024 * 1024, True),
        ("notes/secrets.md", 100, True),
        ("aws_credentials.txt", 100, True),
        ("src/app.py", 4096, False),
        ("src/big.py", 6 * 1024 * 1024, True),
        ("src/app.py", None, False),
    ],
)
def test_is_risky(path: str, size: int | None, expected: bool) -> None:
    assert is_risky(path, size) is expected


# --------------------------------------------------------------------------
# scan_secrets()
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text,expected",
    [
        (f'KEY = "{FAKE_ANTHROPIC}"', ["anthropic api key"]),
        (f"aws_access_key_id={FAKE_AWS}", ["aws access key id"]),
        (f"token: {FAKE_GITHUB}", ["github personal access token"]),
        (f"{FAKE_PRIVATE_KEY}\nMIIEow...\n", ["private key block"]),
        (FAKE_OPENSSH_KEY, ["private key block"]),
    ],
)
def test_scan_secrets_positive(text: str, expected: list[str]) -> None:
    assert scan_secrets(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "def main() -> None:\n    return None\n",
        "",
        "sk-ant-short",
        "AKIA123",
        "ghp_tooshort",
        "-----BEGIN CERTIFICATE-----",
    ],
)
def test_scan_secrets_negative(text: str) -> None:
    assert scan_secrets(text) == []


def test_scan_secrets_multiple_patterns() -> None:
    text = f"{FAKE_AWS}\n{FAKE_ANTHROPIC}\n"
    assert scan_secrets(text) == ["anthropic api key", "aws access key id"]


def test_scan_secrets_reports_each_pattern_once() -> None:
    assert scan_secrets(f"{FAKE_GITHUB} {FAKE_GITHUB}") == ["github personal access token"]


def test_added_lines_by_path_ignores_removals_and_context() -> None:
    diff = (
        "diff --git a/app.py b/app.py\n"
        "--- a/app.py\n"
        "+++ b/app.py\n"
        "@@ -1,2 +1,2 @@\n"
        " context line\n"
        "-old = 1\n"
        "+new = 2\n"
        "diff --git a/notes.md b/notes.md\n"
        "--- /dev/null\n"
        "+++ b/notes.md\n"
        "@@ -0,0 +1 @@\n"
        "+fresh\n"
    )
    assert added_lines_by_path(diff) == {"app.py": ["new = 2"], "notes.md": ["fresh"]}


def test_added_lines_by_path_skips_deleted_files() -> None:
    diff = "--- a/gone.py\n+++ /dev/null\n@@ -1 +0,0 @@\n-was here\n"
    assert added_lines_by_path(diff) == {}


# --------------------------------------------------------------------------
# normalise_pr() and select_pr()
# --------------------------------------------------------------------------


def test_normalise_pr_failing_check() -> None:
    rollup = [
        {"name": "build", "status": "COMPLETED", "conclusion": "FAILURE"},
        {"name": "lint", "status": "COMPLETED", "conclusion": "SUCCESS"},
    ]
    result = normalise_pr(raw_pr(rollup))
    assert result["number"] == 12
    assert result["state"] == "OPEN"
    assert result["base"] == "main"
    assert result["checks"] == {"total": 2, "failing": ["build"], "pending": []}


def test_normalise_pr_pending_check() -> None:
    rollup = [
        {"name": "build", "status": "IN_PROGRESS", "conclusion": None},
        {"context": "ci/legacy", "state": "PENDING"},
    ]
    result = normalise_pr(raw_pr(rollup))
    assert result["checks"] == {"total": 2, "failing": [], "pending": ["build", "ci/legacy"]}


def test_normalise_pr_all_green() -> None:
    rollup = [
        {"name": "build", "status": "COMPLETED", "conclusion": "SUCCESS"},
        {"context": "ci/legacy", "state": "SUCCESS"},
    ]
    result = normalise_pr(raw_pr(rollup))
    assert result["checks"] == {"total": 2, "failing": [], "pending": []}
    assert result["merge_state_status"] == "CLEAN"
    assert result["mergeable"] == "MERGEABLE"


def test_normalise_pr_merged() -> None:
    raw = raw_pr([], state="MERGED", mergedAt="2026-08-30T12:00:00Z", mergeStateStatus="UNKNOWN")
    result = normalise_pr(raw)
    assert result["state"] == "MERGED"
    assert result["merged_at"] == "2026-08-30T12:00:00Z"
    assert result["checks"] == {"total": 0, "failing": [], "pending": []}


@pytest.mark.parametrize("conclusion", ["CANCELLED", "STARTUP_FAILURE", "TIMED_OUT"])
def test_normalise_pr_counts_bad_conclusions_as_failing(conclusion: str) -> None:
    rollup = [{"name": "e2e", "status": "COMPLETED", "conclusion": conclusion}]
    assert normalise_pr(raw_pr(rollup))["checks"]["failing"] == ["e2e"]


def test_select_pr_prefers_open() -> None:
    records = [
        raw_pr([], number=1, state="MERGED", mergedAt="2026-08-30T12:00:00Z"),
        raw_pr([], number=2, state="OPEN"),
    ]
    selected = select_pr(records)
    assert selected is not None
    assert selected["number"] == 2


def test_select_pr_latest_merged() -> None:
    records = [
        raw_pr([], number=1, state="MERGED", mergedAt="2026-08-01T12:00:00Z"),
        raw_pr([], number=3, state="MERGED", mergedAt="2026-08-30T12:00:00Z"),
        raw_pr([], number=2, state="MERGED", mergedAt="2026-08-15T12:00:00Z"),
    ]
    selected = select_pr(records)
    assert selected is not None
    assert selected["number"] == 3


def test_normalise_pr_carries_cross_repo() -> None:
    assert normalise_pr(raw_pr([], isCrossRepository=True))["cross_repo"] is True
    assert normalise_pr(raw_pr([]))["cross_repo"] is False


@pytest.mark.parametrize("state", ["OPEN", "MERGED"])
def test_select_pr_skips_a_fork_on_the_same_head(state: str) -> None:
    fork = raw_pr([], number=9, state=state, mergedAt="2026-09-01", isCrossRepository=True)
    assert select_pr([fork]) is None
    own = raw_pr([], number=2, state=state, mergedAt="2026-08-01", isCrossRepository=False)
    selected = select_pr([fork, own])
    assert selected is not None and selected["number"] == 2


def test_pr_queries_ask_for_the_fork_field(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []
    payload = json.dumps([raw_pr([], number=9, headRefName="feature/x", isCrossRepository=True)])

    def fake(args: list[str], cwd: Path, timeout: int = 30) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, payload, "")

    monkeypatch.setattr(gitstate, "_run", fake)
    assert gitstate.fetch_pr("feature/x", tmp_path) is None
    assert gitstate.fetch_open_prs(tmp_path)[0]["cross_repo"] is True
    for args in calls:
        assert "isCrossRepository" in args[args.index("--json") + 1].split(",")
    # Forks are filtered after the query, so the limits leave room for the owner's own PRs.
    assert [args[args.index("--limit") + 1] for args in calls] == ["20", "100"]


def test_select_pr_closed_only_is_none() -> None:
    assert select_pr([raw_pr([], number=1, state="CLOSED")]) is None


def test_select_pr_empty_is_none() -> None:
    assert select_pr([]) is None


def test_select_pr_ignores_non_dict_records() -> None:
    assert select_pr(["nonsense", 7]) is None  # type: ignore[list-item]


# --------------------------------------------------------------------------
# _unquote_path()
# --------------------------------------------------------------------------


def test_unquote_path_plain() -> None:
    assert _unquote_path("src/app.py") == "src/app.py"


def test_unquote_path_octal_utf8() -> None:
    assert _unquote_path('"caf\\303\\251.txt"') == "café.txt"


def test_unquote_path_escaped_quote() -> None:
    assert _unquote_path('"odd\\"name.txt"') == 'odd"name.txt'


# --------------------------------------------------------------------------
# repo fixtures
# --------------------------------------------------------------------------


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(repo),
        check=True,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.stdout.strip()


def _init(repo: Path, branch: str = "main") -> None:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", branch)
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "test@example.com")


def _commit(repo: Path, name: str, body: str, message: str) -> str:
    (repo / name).write_text(body, encoding="utf-8")
    _git(repo, "add", name)
    _git(repo, "commit", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def _probe(repo: Path, *args: str, fetch: bool = False) -> dict[str, Any]:
    env = dict(os.environ, GITSTATE_NO_GH="1")
    if fetch:
        env.pop("GITSTATE_NO_FETCH", None)
    else:
        env["GITSTATE_NO_FETCH"] = "1"
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=str(repo),
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return json.loads(proc.stdout)


# --------------------------------------------------------------------------
# state -- end to end
# --------------------------------------------------------------------------


@needs_git
def test_state_smoke(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init(repo)
    _commit(repo, "README.md", "hello\n", "Add readme")
    _git(repo, "checkout", "-b", "feature/x")
    (repo / "new.txt").write_text("work in progress\n", encoding="utf-8")

    state = _probe(repo, "state")
    assert state["branch"] == "feature/x"
    assert state["main_branch"] == "main"
    assert state["on_main"] is False
    assert state["dirty"] == ["new.txt"]
    assert state["risky_paths"] == []
    assert state["risky_content"] == []
    assert state["fetched"] is False
    assert state["gh_available"] is False
    assert state["pr"] is None
    assert state["next"]["action"] == "commit_push"

    _git(repo, "add", "new.txt")
    _git(repo, "commit", "-m", "Add work in progress")

    state = _probe(repo, "state")
    assert state["dirty"] == []
    assert state["upstream"] is None
    assert state["ahead_of_main"] == 1
    assert state["next"]["action"] == "push"


@needs_git
def test_state_keeps_first_path_of_modified_file(tmp_path: Path) -> None:
    """An unstaged change is reported as " M path"; the leading column must survive."""
    repo = tmp_path / "repo"
    _init(repo)
    _commit(repo, "CLAUDE.md", "one\n", "Add notes")
    (repo / "CLAUDE.md").write_text("two\n", encoding="utf-8")

    state = _probe(repo, "state")
    assert state["dirty"] == ["CLAUDE.md"]
    assert state["on_main"] is True
    assert state["next"]["action"] == "branch_then_commit"


@needs_git
def test_state_flags_no_main_branch(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init(repo, branch="trunk")
    _commit(repo, "README.md", "hello\n", "Add readme")

    state = _probe(repo, "state")
    assert state["main_branch"] is None
    assert state["on_main"] is False
    assert state["ahead_of_main"] == 0
    assert state["next"]["action"] == "flag_no_main"


@needs_git
def test_state_finds_secret_in_untracked_file(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init(repo)
    _commit(repo, "README.md", "hello\n", "Add readme")
    (repo / "config.py").write_text(f'TOKEN = "{FAKE_GITHUB}"\n', encoding="utf-8")

    state = _probe(repo, "state")
    assert state["risky_content"] == ["config.py: github personal access token"]
    assert state["next"]["action"] == "flag_risky_files"


@needs_git
def test_state_finds_secret_in_tracked_diff(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init(repo)
    _commit(repo, "settings.py", "DEBUG = True\n", "Add settings")
    (repo / "settings.py").write_text(f'DEBUG = True\nKEY = "{FAKE_ANTHROPIC}"\n', encoding="utf-8")

    state = _probe(repo, "state")
    assert state["risky_content"] == ["settings.py: anthropic api key"]


@needs_git
def test_state_ignores_binary_untracked_file(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init(repo)
    _commit(repo, "README.md", "hello\n", "Add readme")
    (repo / "blob.bin").write_bytes(b"\x00\x01" + FAKE_AWS.encode("utf-8"))

    state = _probe(repo, "state")
    assert state["risky_content"] == []


@needs_git
def test_dirty_paths_reports_the_new_name_of_a_rename(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init(repo)
    _commit(repo, "old.txt", "content\n", "Add old")
    _git(repo, "mv", "old.txt", "new.txt")

    status = _git(repo, "status", "--porcelain=v1")
    assert status.startswith("R")
    assert dirty_paths(repo) == ["new.txt"]


@needs_git
def test_state_uses_origin_main_for_ahead_of_main(tmp_path: Path) -> None:
    """Local main can be stale; the branch must be measured against origin/main."""
    bare = tmp_path / "origin.git"
    bare.mkdir()
    _git(bare, "init", "--bare", "-b", "main")
    url = bare.as_posix()

    alice = tmp_path / "alice"
    _init(alice)
    _commit(alice, "README.md", "one\n", "Add readme")
    _git(alice, "remote", "add", "origin", url)
    _git(alice, "push", "-u", "origin", "main")

    bob = tmp_path / "bob"
    bob.mkdir()
    _git(tmp_path, "clone", url, "bob")
    _git(bob, "config", "user.name", "Bob")
    _git(bob, "config", "user.email", "bob@example.com")
    _commit(bob, "b.txt", "two\n", "Add b")
    _git(bob, "push", "origin", "main")

    # Alice branches off the *remote* main, leaving her local main a commit behind.
    _git(alice, "fetch", "origin")
    _git(alice, "checkout", "-b", "feature/y", "origin/main")
    _commit(alice, "c.txt", "three\n", "Add c")
    _git(alice, "push", "-u", "origin", "feature/y")

    _git(bob, "fetch", "origin")
    _git(bob, "checkout", "feature/y")
    _commit(bob, "d.txt", "four\n", "Add d")
    _git(bob, "push", "origin", "feature/y")

    _commit(alice, "e.txt", "five\n", "Add e")

    state = _probe(alice, "state", fetch=True)
    assert state["fetched"] is True
    assert state["branch"] == "feature/y"
    assert state["upstream"] == "origin/feature/y"
    assert state["ahead"] == 1
    assert state["behind"] == 1
    # Local main is one commit behind origin/main, so the two references differ.
    assert state["main_behind_origin"] == 1
    assert state["main_ahead_of_origin"] == 0
    # Against origin/main: "Add c" and "Add e". Against stale local main it would be 3.
    assert state["ahead_of_main"] == 2
    assert state["next"]["action"] == "push"


@needs_git
def test_state_follows_the_configured_trunk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITSTATE_NO_GH", "1")
    monkeypatch.setenv("GITSTATE_NO_FETCH", "1")
    bare = tmp_path / "origin.git"
    bare.mkdir()
    _git(bare, "init", "--bare", "-b", "main")
    repo = tmp_path / "repo"
    _init(repo)
    _commit(repo, "README.md", "hello\n", "Add readme")
    _git(repo, "remote", "add", "origin", bare.as_posix())
    _git(repo, "branch", "dev")
    _git(repo, "push", "-u", "origin", "main", "dev")

    # Unset: origin has dev, so the probe asks for the setting before anything else.
    state = gather_state(repo)
    assert state["trunk"] == "main"
    assert state["trunk_configured"] is False
    assert state["trunk_candidates"] == ["dev"]
    assert state["next"]["action"] == "flag_trunk_unset"
    assert state["next"]["trunk"] == "main"

    _git(repo, "config", "roadmap.trunk", "dev")
    _git(repo, "checkout", "dev")
    _commit(repo, "dev.txt", "dev\n", "Add dev work")
    _git(repo, "push", "origin", "dev")

    state = gather_state(repo)
    assert state["trunk"] == "dev"
    assert state["trunk_configured"] is True
    assert state["trunk_candidates"] == []
    assert state["trunk_missing"] is False
    assert state["on_trunk"] is True
    assert state["on_main"] is False
    assert state["release_prs"] == []
    assert state["next"]["action"] == "clean"
    assert state["next"]["trunk"] == "dev"

    _git(repo, "checkout", "main")
    assert gather_state(repo)["next"]["action"] == "switch_trunk"

    _git(repo, "checkout", "-b", "feature/a", "dev")
    _commit(repo, "a.txt", "a\n", "Add a")
    state = gather_state(repo)
    assert state["on_trunk"] is False
    assert state["ahead_of_trunk"] == 1
    assert state["ahead_of_main"] == 2
    assert state["next"]["action"] == "push"

    # .git/config is shared, so a linked worktree sees the same trunk.
    _git(repo, "worktree", "add", "-b", "feature/b", str(tmp_path / "wt-b"), "dev")
    assert gather_state(tmp_path / "wt-b")["trunk"] == "dev"

    _git(repo, "config", "roadmap.trunk", "nope")
    state = gather_state(repo)
    assert state["trunk_missing"] is True
    assert state["next"]["action"] == "flag_trunk_missing"


@needs_git
def test_a_tag_named_like_the_trunk_does_not_shadow_the_branch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tag ``dev`` on an old commit must not stand in for branch ``dev``.

    Bare ``dev`` resolves to the tag, so ``--abbrev-ref HEAD`` printed ``heads/dev`` and
    ``origin/dev...dev`` counted the tag as many commits behind a trunk that is in sync.
    """
    monkeypatch.setenv("GITSTATE_NO_GH", "1")
    monkeypatch.setenv("GITSTATE_NO_FETCH", "1")
    bare = tmp_path / "origin.git"
    bare.mkdir()
    _git(bare, "init", "--bare", "-b", "main")
    repo = tmp_path / "repo"
    _init(repo)
    _commit(repo, "README.md", "one\n", "Add readme")
    _git(repo, "tag", "dev")
    _git(repo, "checkout", "-b", "dev")
    _commit(repo, "dev.txt", "dev\n", "Add dev work")
    _commit(repo, "more.txt", "more\n", "Add more dev work")
    _git(repo, "remote", "add", "origin", bare.as_posix())
    # a bare ``dev`` refspec matches both the tag and the branch, so push qualified
    _git(repo, "push", "-u", "origin", "main", "refs/heads/dev:refs/heads/dev")
    _git(repo, "config", "roadmap.trunk", "dev")
    assert _git(repo, "rev-parse", "--abbrev-ref", "HEAD") == "heads/dev"

    assert gitstate.current_branch(repo) == "dev"
    assert gitstate._origin_pair("dev", repo) == (0, 0)
    assert gitstate._origin_synced("dev", repo) is True
    state = gather_state(repo)
    assert state["branch"] == "dev"
    assert state["on_trunk"] is True
    assert (state["trunk_behind_origin"], state["trunk_ahead_of_origin"]) == (0, 0)
    assert state["next"]["action"] == "clean"

    release = gather_release_state(repo)
    assert release["branch"] == "dev"
    assert release["on_trunk"] is True
    assert release["trunk_synced"] is True

    # Without origin/dev the local fallback is qualified, so the tag cannot answer for it.
    _git(repo, "update-ref", "-d", "refs/remotes/origin/dev")
    assert gitstate.resolve_trunk_ref("dev", repo) == "refs/heads/dev"
    _git(repo, "checkout", "-b", "feature/a")
    _commit(repo, "a.txt", "a\n", "Add a")
    assert gather_state(repo)["ahead_of_trunk"] == 1


@needs_git
def test_integration_branches_ignore_a_same_named_tag(tmp_path: Path) -> None:
    """``refname:short`` printed ``heads/<b>`` when a tag ``<b>`` exists, so the probe asked
    git about ``refs/heads/heads/<b>`` and listed the wrong name."""
    repo = tmp_path / "repo"
    _init(repo)
    _commit(repo, "README.md", "one", "Add readme")
    _git(repo, "tag", "feature/integrate-x")
    _git(repo, "checkout", "-q", "-b", "feature/integrate-x")
    _commit(repo, "x.txt", "x", "Add x")
    _git(repo, "checkout", "-q", "-b", "feature/a", "main")
    _commit(repo, "a.txt", "a", "Add a")
    _git(repo, "switch", "-q", "feature/integrate-x")
    _git(repo, "merge", "-q", "--no-edit", "refs/heads/feature/a")
    _git(repo, "checkout", "-q", "main")
    assert gitstate.open_integration_branches("refs/heads/main", repo) == ["feature/integrate-x"]
    assert gitstate._integrated_in("feature/a", repo) == "feature/integrate-x"


@needs_git
def test_current_branch_is_none_when_detached(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init(repo)
    sha = _commit(repo, "README.md", "one\n", "Add readme")
    assert gitstate.current_branch(repo) == "main"
    _git(repo, "checkout", "--detach", sha)
    assert gitstate.current_branch(repo) is None


@needs_git
def test_state_resolves_a_trunk_that_exists_only_on_origin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITSTATE_NO_GH", "1")
    monkeypatch.setenv("GITSTATE_NO_FETCH", "1")
    repo = tmp_path / "repo"
    _init(repo)
    _commit(repo, "README.md", "hello\n", "Add readme")
    _bare_origin(tmp_path, repo)
    _git(repo, "branch", "dev")
    _git(repo, "push", "origin", "dev")
    _git(repo, "branch", "-D", "dev")
    _git(repo, "config", "roadmap.trunk", "dev")

    state = gather_state(repo)
    assert state["trunk"] == "dev"
    assert state["trunk_missing"] is False
    assert state["trunk_on_origin"] is True
    assert state["next"]["action"] == "switch_trunk"


@needs_git
def test_state_flags_a_trunk_that_was_never_pushed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITSTATE_NO_GH", "1")
    monkeypatch.setenv("GITSTATE_NO_FETCH", "1")
    repo = tmp_path / "repo"
    _init(repo)
    _commit(repo, "README.md", "hello\n", "Add readme")
    _bare_origin(tmp_path, repo)
    _git(repo, "checkout", "-b", "dev")
    _git(repo, "config", "roadmap.trunk", "dev")

    state = gather_state(repo)
    assert state["trunk_on_origin"] is False
    assert state["next"]["action"] == "flag_trunk_unpushed"
    assert "git push -u origin dev" in state["next"]["reason"]


@needs_git
def test_state_finds_the_trunk_in_a_linked_worktree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITSTATE_NO_GH", "1")
    monkeypatch.setenv("GITSTATE_NO_FETCH", "1")
    repo = tmp_path / "repo"
    _init(repo)
    _commit(repo, "README.md", "hello\n", "Add readme")
    _git(repo, "branch", "dev")
    _git(repo, "config", "roadmap.trunk", "dev")
    _git(repo, "checkout", "-b", "feature/a")
    assert gather_state(repo)["trunk_checked_out_in"] is None

    _git(repo, "worktree", "add", str(tmp_path / "wt-dev"), "dev")
    held = gather_state(repo)["trunk_checked_out_in"]
    assert held is not None
    assert Path(held).resolve() == (tmp_path / "wt-dev").resolve()
    # From the tree that holds the trunk, the trunk is not elsewhere.
    assert gather_state(tmp_path / "wt-dev")["trunk_checked_out_in"] is None


@needs_git
def test_state_follows_the_trunk_into_its_worktree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITSTATE_NO_GH", "1")
    monkeypatch.setenv("GITSTATE_NO_FETCH", "1")
    repo = tmp_path / "repo"
    _init(repo)
    _commit(repo, "README.md", "hello\n", "Add readme")
    _bare_origin(tmp_path, repo)
    _git(repo, "branch", "dev")
    _git(repo, "push", "-u", "origin", "dev")
    _git(repo, "config", "roadmap.trunk", "dev")
    assert gather_state(repo)["next"]["action"] == "switch_trunk"

    wt_dev = tmp_path / "wt-dev"
    _git(repo, "worktree", "add", str(wt_dev), "dev")
    result = gather_state(repo)["next"]
    assert result["action"] == "follow_trunk"
    assert Path(result["target"]["path"]).resolve() == wt_dev.resolve()
    assert result["target"]["dirty_count"] == 0
    # The tree that holds the trunk has nothing to follow.
    assert gather_state(wt_dev)["next"]["action"] == "clean"

    # Uncommitted work in home is what the follow folds.
    (wt_dev / "notes.txt").write_text("wip\n", encoding="utf-8")
    state = gather_state(repo)
    assert state["trunk_worktree_dirty"] == 1
    assert state["trunk_worktree_missing"] is False
    assert state["next"]["action"] == "follow_trunk"
    assert state["next"]["target"]["dirty_count"] == 1
    assert gather_state(wt_dev)["next"]["action"] == "branch_then_commit"

    # A registered worktree whose folder is gone is flagged, never followed.
    shutil.rmtree(wt_dev)
    state = gather_state(repo)
    assert state["trunk_worktree_missing"] is True
    assert state["trunk_worktree_dirty"] == 0
    assert state["next"]["action"] == "flag_trunk_worktree_missing"


# --------------------------------------------------------------------------
# prod-state
# --------------------------------------------------------------------------


@needs_git
def test_prod_state_target_relationships(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init(repo)
    first = _commit(repo, "a.txt", "one\n", "Add a")
    _commit(repo, "b.txt", "two\n", "Add b")
    _git(repo, "tag", "-a", "prod", "-m", "prod")
    _commit(repo, "c.txt", "three\n", "Add c")

    at_head = gather_prod_state(repo)
    prod_commit = _git(repo, "rev-parse", "prod^{commit}")
    # Peeled to the commit, never the annotated tag's own object.
    assert at_head["prod_full_sha"] == prod_commit
    assert at_head["prod_full_sha"] != _git(repo, "rev-parse", "refs/tags/prod")
    assert at_head["prod_sha"] == _git(repo, "rev-parse", "--short", prod_commit)
    assert at_head["origin_prod_full_sha"] is None
    assert at_head["origin_prod_sha"] is None
    assert at_head["commits_since_prod"] == 1
    assert at_head["prod_is_ancestor_of_head"] is True
    assert at_head["target_is_descendant_of_prod"] is True
    assert at_head["target_is_ancestor_of_prod"] is False
    assert at_head["target_is_on_main_history"] is True
    assert at_head["target_full_sha"] == _git(repo, "rev-parse", "HEAD")
    assert at_head["on_main"] is True
    assert at_head["clean"] is True
    assert at_head["main_synced"] is True

    rollback = gather_prod_state(repo, target=first)
    assert rollback["target_full_sha"] == first
    assert rollback["target_is_ancestor_of_prod"] is True
    assert rollback["target_is_descendant_of_prod"] is False
    assert rollback["target_is_on_main_history"] is True
    # HEAD-relative fields are unchanged by --target.
    assert rollback["commits_since_prod"] == 1
    assert rollback["prod_is_ancestor_of_head"] is True


@needs_git
def test_prod_state_without_a_prod_tag(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init(repo)
    _commit(repo, "a.txt", "one\n", "Add a")

    result = _probe(repo, "prod-state")
    assert result["prod_sha"] is None
    assert result["prod_full_sha"] is None
    assert result["commits_since_prod"] is None
    assert result["target_is_ancestor_of_prod"] is None
    assert result["target_is_descendant_of_prod"] is None
    assert result["target_sha"] == result["head_sha"]


@needs_git
def test_prod_state_off_main_history(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init(repo)
    _commit(repo, "a.txt", "one\n", "Add a")
    _git(repo, "checkout", "-b", "feature/z")
    _commit(repo, "b.txt", "two\n", "Add b")

    result = _probe(repo, "prod-state")
    assert result["on_main"] is False
    assert result["target_is_on_main_history"] is False
    assert result["head_is_on_main_history"] is False


@needs_git
def test_prod_state_unresolvable_target_errors(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init(repo)
    _commit(repo, "a.txt", "one\n", "Add a")

    env = dict(os.environ, GITSTATE_NO_GH="1", GITSTATE_NO_FETCH="1")
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "prod-state", "--target", "does-not-exist"],
        cwd=str(repo),
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    assert proc.returncode == 1
    assert json.loads(proc.stdout) == {"error": "cannot resolve target: does-not-exist"}


def _bare_origin(tmp_path: Path, repo: Path) -> Path:
    """A bare ``origin`` for ``repo`` with ``main`` pushed."""
    bare = tmp_path / "origin.git"
    bare.mkdir()
    _git(bare, "init", "--bare", "-b", "main")
    _git(repo, "remote", "add", "origin", bare.as_posix())
    _git(repo, "push", "-u", "origin", "main")
    return bare


@needs_git
def test_prod_state_reports_a_capitalised_prod_tag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITSTATE_NO_FETCH", "1")
    repo = tmp_path / "repo"
    _init(repo)
    head = _commit(repo, "a.txt", "one\n", "Add a")
    _git(repo, "tag", "-a", "Prod", "-m", "prod")
    _commit(repo, "b.txt", "two\n", "Add b")

    result = gather_prod_state(repo)
    # Annotated tags are peeled to the commit they name, not the tag object.
    assert result["prod_variants"] == [
        {
            "name": "Prod",
            "sha": _git(repo, "rev-parse", "--short", head),
            "full_sha": head,
            "local_full_sha": head,
            "origin_full_sha": None,
            "where": "local",
        }
    ]


@needs_git
def test_prod_state_lowercase_prod_is_not_a_variant(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init(repo)
    _commit(repo, "a.txt", "one\n", "Add a")
    _git(repo, "tag", "-a", "prod", "-m", "prod")

    result = _probe(repo, "prod-state")
    assert result["prod_variants"] == []
    assert result["prod_sha"] is not None


@needs_git
def test_prod_state_finds_variants_on_origin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GITSTATE_NO_FETCH", raising=False)
    monkeypatch.setenv("GITSTATE_NO_GH", "1")
    repo = tmp_path / "repo"
    _init(repo)
    head = _commit(repo, "a.txt", "one\n", "Add a")
    _bare_origin(tmp_path, repo)
    _git(repo, "tag", "-a", "Prod", "-m", "prod")
    _git(repo, "push", "origin", "refs/tags/Prod")

    both = gather_prod_state(repo)["prod_variants"]
    assert [(item["name"], item["where"], item["full_sha"]) for item in both] == [
        ("Prod", "both", head)
    ]
    assert (both[0]["local_full_sha"], both[0]["origin_full_sha"]) == (head, head)

    # Remote only: the peeled ls-remote line gives the commit. Keep the probe's
    # fetch from re-creating the local tag.
    _git(repo, "tag", "-d", "Prod")
    monkeypatch.setattr(gitstate, "maybe_fetch", lambda root: False)
    remote = gather_prod_state(repo)["prod_variants"]
    assert [(item["name"], item["where"], item["full_sha"]) for item in remote] == [
        ("Prod", "origin", head)
    ]

    assert remote[0]["local_full_sha"] is None
    assert remote[0]["origin_full_sha"] == head

    # GITSTATE_NO_FETCH also skips the remote listing.
    monkeypatch.setenv("GITSTATE_NO_FETCH", "1")
    assert gather_prod_state(repo)["prod_variants"] == []


@needs_git
def test_prod_state_variant_whose_two_sides_disagree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GITSTATE_NO_FETCH", raising=False)
    monkeypatch.setenv("GITSTATE_NO_GH", "1")
    # The remote listing needs the network path, so only the fetch is stubbed:
    # it would otherwise refuse to clobber, or replace, the local tag.
    monkeypatch.setattr(gitstate, "maybe_fetch", lambda root: False)
    repo = tmp_path / "repo"
    _init(repo)
    first = _commit(repo, "a.txt", "one\n", "Add a")
    second = _commit(repo, "b.txt", "two\n", "Add b")
    _bare_origin(tmp_path, repo)
    _git(repo, "tag", "Prod", first)
    _git(repo, "push", "origin", "refs/tags/Prod")
    _git(repo, "tag", "-d", "Prod")
    _git(repo, "tag", "Prod", second)

    variants = gather_prod_state(repo)["prod_variants"]
    assert len(variants) == 1
    assert variants[0]["where"] == "both"
    assert variants[0]["local_full_sha"] == second
    assert variants[0]["origin_full_sha"] == first


@needs_git
def test_prod_state_reads_origin_prod_beside_a_variant(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GITSTATE_NO_FETCH", raising=False)
    monkeypatch.setenv("GITSTATE_NO_GH", "1")
    monkeypatch.setattr(gitstate, "maybe_fetch", lambda root: False)
    repo = tmp_path / "repo"
    _init(repo)
    first = _commit(repo, "a.txt", "one\n", "Add a")
    second = _commit(repo, "b.txt", "two\n", "Add b")
    bare = _bare_origin(tmp_path, repo)
    # Packed refs keep both spellings apart even on a case-insensitive filesystem.
    _git(bare, "update-ref", "refs/tags/prod", second)
    _git(bare, "pack-refs", "--all")
    _git(bare, "update-ref", "refs/tags/Prod", first)
    _git(bare, "pack-refs", "--all")

    result = gather_prod_state(repo)
    assert result["origin_prod_full_sha"] == second
    assert result["origin_prod_sha"] == _git(repo, "rev-parse", "--short", second)
    variants = result["prod_variants"]
    assert [(item["name"], item["where"], item["origin_full_sha"]) for item in variants] == [
        ("Prod", "origin", first)
    ]
    # No local prod tag: the local fields stay empty.
    assert result["prod_full_sha"] is None

    monkeypatch.setenv("GITSTATE_NO_FETCH", "1")
    assert gather_prod_state(repo)["origin_prod_full_sha"] is None


# --------------------------------------------------------------------------
# vtag-next -- end to end
# --------------------------------------------------------------------------


@needs_git
def test_vtag_next_end_to_end(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init(repo)
    _commit(repo, "a.txt", "one\n", "Add a")
    _git(repo, "tag", "V1.9")
    _git(repo, "tag", "V1.10")
    _commit(repo, "b.txt", "two\n", "Add b")

    result = _probe(repo, "vtag-next")
    assert result["latest"] == "V1.10"
    assert result["proposed"] == "V1.11"
    assert len(result["commits_since"]) == 1
    assert result["commits_since"][0].endswith("Add b")
    assert result["head_sha"] == _git(repo, "rev-parse", "--short", "HEAD")

    major = _probe(repo, "vtag-next", "--major")
    assert major["proposed"] == "V2.0"


# --------------------------------------------------------------------------
# release-state -- end to end
# --------------------------------------------------------------------------


def _release_repo(tmp_path: Path) -> Path:
    """A clone with ``main`` and ``dev`` on a bare origin, trunk ``dev``, on dev."""
    repo = tmp_path / "repo"
    _init(repo)
    _commit(repo, "README.md", "hello\n", "Add readme")
    _bare_origin(tmp_path, repo)
    _git(repo, "branch", "dev")
    _git(repo, "push", "-u", "origin", "dev")
    _git(repo, "config", "roadmap.trunk", "dev")
    _git(repo, "checkout", "dev")
    return repo


@needs_git
def test_release_state_ignores_a_fork_pr_on_the_trunk_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A fork's PR whose head is also named after the trunk is not the release PR."""
    monkeypatch.setenv("GITSTATE_NO_FETCH", "1")
    repo = _release_repo(tmp_path)
    fork = make_pr(number=9, head="dev", base="main", cross_repo=True)
    own = make_pr(number=4, head="dev", base="main")
    monkeypatch.setattr(gitstate, "gh_available", lambda cwd: True)
    monkeypatch.setattr(gitstate, "fetch_open_prs", lambda cwd: [fork])
    assert gather_release_state(repo)["release_pr"] is None
    monkeypatch.setattr(gitstate, "fetch_open_prs", lambda cwd: [fork, own])
    assert gather_release_state(repo)["release_pr"]["number"] == 4


@needs_git
def test_release_state_counts_the_commits_to_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITSTATE_NO_GH", "1")
    monkeypatch.setenv("GITSTATE_NO_FETCH", "1")
    repo = _release_repo(tmp_path)
    _commit(repo, "one.txt", "1\n", "Add one")
    _commit(repo, "two.txt", "2\n", "Add two")
    _git(repo, "push", "origin", "dev")

    result = gather_release_state(repo)
    assert set(result) == {
        "trunk",
        "trunk_configured",
        "main_branch",
        "branch",
        "on_trunk",
        "clean",
        "trunk_synced",
        "main_synced",
        "main_ahead_of_trunk",
        "trunk_ahead_of_main",
        "trunk_sha",
        "commits",
        "release_pr",
        "gh_available",
        "main_checked_out_elsewhere",
    }
    assert result["trunk"] == "dev"
    assert result["trunk_configured"] is True
    assert result["main_branch"] == "main"
    assert result["branch"] == "dev"
    assert result["on_trunk"] is True
    assert result["clean"] is True
    assert result["trunk_synced"] is True
    assert result["main_synced"] is True
    assert result["trunk_ahead_of_main"] == 2
    assert result["main_ahead_of_trunk"] == 0
    assert result["trunk_sha"] == _git(repo, "rev-parse", "origin/dev")
    assert [line.split(" ", 1)[1] for line in result["commits"]] == ["Add two", "Add one"]
    assert result["release_pr"] is None
    assert result["gh_available"] is False
    assert result["main_checked_out_elsewhere"] is False

    _commit(repo, "three.txt", "3\n", "Add three")
    unpushed = gather_release_state(repo)
    assert unpushed["trunk_synced"] is False
    # Counts come from origin, so the unpushed commit is not part of the release.
    assert unpushed["trunk_ahead_of_main"] == 2
    assert unpushed["trunk_sha"] == _git(repo, "rev-parse", "origin/dev")
    assert unpushed["trunk_sha"] != _git(repo, "rev-parse", "dev")


@needs_git
def test_release_state_caps_the_commit_list_but_not_the_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITSTATE_NO_GH", "1")
    monkeypatch.setenv("GITSTATE_NO_FETCH", "1")
    monkeypatch.setattr(gitstate, "LOG_CAP", 2)
    repo = _release_repo(tmp_path)
    for index in range(3):
        _commit(repo, f"f{index}.txt", f"{index}\n", f"Add f{index}")
    _git(repo, "push", "origin", "dev")

    result = gather_release_state(repo)
    assert result["trunk_ahead_of_main"] == 3
    assert [line.split(" ", 1)[1] for line in result["commits"]] == ["Add f2", "Add f1"]


@needs_git
def test_release_state_flags_main_commits_the_trunk_lacks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITSTATE_NO_GH", "1")
    monkeypatch.setenv("GITSTATE_NO_FETCH", "1")
    repo = _release_repo(tmp_path)
    _git(repo, "checkout", "main")
    _commit(repo, "hotfix.txt", "fix\n", "Add hotfix")
    _git(repo, "push", "origin", "main")
    _git(repo, "checkout", "dev")

    result = gather_release_state(repo)
    assert result["main_ahead_of_trunk"] == 1
    assert result["trunk_ahead_of_main"] == 0
    assert result["commits"] == []


def _release_merge(repo: Path) -> None:
    """Merge dev into main with a merge commit, as a release PR does, and push main."""
    _git(repo, "checkout", "main")
    _git(repo, "merge", "--no-ff", "-m", "Release dev to main", "dev")
    _git(repo, "push", "origin", "main")
    _git(repo, "checkout", "dev")


@needs_git
def test_release_state_ignores_empty_release_merges(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITSTATE_NO_GH", "1")
    monkeypatch.setenv("GITSTATE_NO_FETCH", "1")
    repo = _release_repo(tmp_path)
    _commit(repo, "one.txt", "1\n", "Add one")
    _git(repo, "push", "origin", "dev")
    _release_merge(repo)

    # The release merge exists only on main but adds nothing dev lacks.
    assert gather_release_state(repo)["main_ahead_of_trunk"] == 0

    _commit(repo, "two.txt", "2\n", "Add two")
    _git(repo, "push", "origin", "dev")
    _release_merge(repo)
    _commit(repo, "three.txt", "3\n", "Add three")
    _git(repo, "push", "origin", "dev")

    # Two release merges in a row, never merged back into dev.
    result = gather_release_state(repo)
    assert result["main_ahead_of_trunk"] == 0
    assert result["trunk_ahead_of_main"] == 1


@needs_git
def test_release_state_counts_a_hotfix_beside_release_merges(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITSTATE_NO_GH", "1")
    monkeypatch.setenv("GITSTATE_NO_FETCH", "1")
    repo = _release_repo(tmp_path)
    _commit(repo, "one.txt", "1\n", "Add one")
    _git(repo, "push", "origin", "dev")
    _release_merge(repo)
    _git(repo, "checkout", "main")
    _commit(repo, "hotfix.txt", "fix\n", "Add hotfix")
    _git(repo, "push", "origin", "main")
    _git(repo, "checkout", "dev")

    # The first release merge is empty; the hotfix counts.
    assert gather_release_state(repo)["main_ahead_of_trunk"] == 1

    _commit(repo, "two.txt", "2\n", "Add two")
    _git(repo, "push", "origin", "dev")
    _release_merge(repo)

    # The second release merge has the hotfix as a parent, so it counts too.
    assert gather_release_state(repo)["main_ahead_of_trunk"] == 2


@needs_git
def test_release_state_counts_a_merge_that_changed_the_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITSTATE_NO_GH", "1")
    monkeypatch.setenv("GITSTATE_NO_FETCH", "1")
    repo = _release_repo(tmp_path)
    _commit(repo, "one.txt", "1\n", "Add one")
    _git(repo, "push", "origin", "dev")
    _git(repo, "checkout", "main")
    _git(repo, "merge", "--no-ff", "--no-commit", "dev")
    (repo / "one.txt").write_text("changed in the merge\n", encoding="utf-8")
    _git(repo, "add", "one.txt")
    _git(repo, "commit", "-m", "Release dev to main")
    _git(repo, "push", "origin", "main")
    _git(repo, "checkout", "dev")

    assert gather_release_state(repo)["main_ahead_of_trunk"] == 1


@needs_git
def test_release_state_counts_a_merge_that_dropped_the_trunk_side(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITSTATE_NO_GH", "1")
    monkeypatch.setenv("GITSTATE_NO_FETCH", "1")
    repo = _release_repo(tmp_path)
    _commit(repo, "one.txt", "1\n", "Add one")
    _git(repo, "push", "origin", "dev")
    _git(repo, "checkout", "main")
    # Keeps main's tree: every parent is in dev, but dev's one.txt is gone.
    _git(repo, "merge", "--no-ff", "-s", "ours", "-m", "Release dev to main", "dev")
    _git(repo, "push", "origin", "main")
    _git(repo, "checkout", "dev")

    assert gather_release_state(repo)["main_ahead_of_trunk"] == 1


@needs_git
def test_release_state_ignores_an_empty_octopus_release_merge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITSTATE_NO_GH", "1")
    monkeypatch.setenv("GITSTATE_NO_FETCH", "1")
    repo = _release_repo(tmp_path)
    _commit(repo, "one.txt", "1\n", "Add one")
    _git(repo, "branch", "side")
    _commit(repo, "two.txt", "2\n", "Add two")
    _git(repo, "push", "origin", "dev")
    _git(repo, "checkout", "-b", "spur", "side")
    _commit(repo, "spur.txt", "s\n", "Add spur")
    _git(repo, "checkout", "dev")
    _git(repo, "merge", "--no-ff", "-m", "Merge spur", "spur")
    _git(repo, "push", "origin", "dev")
    # The octopus tree equals dev's tip, which holds every other parent: empty.
    _git(repo, "checkout", "main")
    _git(repo, "merge", "--no-ff", "-m", "Release", "dev", "spur")
    _git(repo, "push", "origin", "main")
    _git(repo, "checkout", "dev")

    assert gather_release_state(repo)["main_ahead_of_trunk"] == 0


@needs_git
def test_release_state_sees_main_in_a_linked_worktree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITSTATE_NO_GH", "1")
    monkeypatch.setenv("GITSTATE_NO_FETCH", "1")
    repo = _release_repo(tmp_path)
    _git(repo, "worktree", "add", str(tmp_path / "wt-main"), "main")

    assert gather_release_state(repo)["main_checked_out_elsewhere"] is True
    # From the tree that holds main, main is not "elsewhere".
    assert gather_release_state(tmp_path / "wt-main")["main_checked_out_elsewhere"] is False


@needs_git
def test_release_state_without_a_trunk_has_nothing_to_release(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init(repo)
    _commit(repo, "README.md", "hello\n", "Add readme")

    result = _probe(repo, "release-state")
    assert result["trunk"] == "main"
    assert result["trunk_configured"] is False
    assert result["on_trunk"] is True
    assert result["trunk_ahead_of_main"] == 0
    assert result["main_ahead_of_trunk"] == 0
    assert result["commits"] == []
    assert result["release_pr"] is None


def test_parser_accepts_release_state() -> None:
    assert build_parser().parse_args(["release-state"]).command == "release-state"


# --------------------------------------------------------------------------
# parse_worktrees()
# --------------------------------------------------------------------------


def test_parse_worktrees_primary_and_linked() -> None:
    porcelain = (
        "worktree /repo\n"
        "HEAD 1111111111111111111111111111111111111111\n"
        "branch refs/heads/main\n"
        "\n"
        "worktree /wt/a\n"
        "HEAD 2222222222222222222222222222222222222222\n"
        "branch refs/heads/feature/a\n"
        "\n"
    )
    entries = parse_worktrees(porcelain)
    assert [entry["path"] for entry in entries] == ["/repo", "/wt/a"]
    assert [entry["branch"] for entry in entries] == ["main", "feature/a"]
    assert entries[1]["head"] == "2" * 40
    assert entries[0]["detached"] is False
    assert entries[0]["bare"] is False
    assert entries[0]["locked"] is False
    assert entries[0]["prunable"] is False


def test_parse_worktrees_detached_has_no_branch() -> None:
    porcelain = "worktree /wt/d\nHEAD " + "3" * 40 + "\ndetached\n"
    entry = parse_worktrees(porcelain)[0]
    assert entry["detached"] is True
    assert entry["branch"] is None


def test_parse_worktrees_bare_entry() -> None:
    entry = parse_worktrees("worktree /repo.git\nbare\n")[0]
    assert entry["bare"] is True
    assert entry["head"] is None
    assert entry["branch"] is None


def test_parse_worktrees_locked_and_prunable_reasons() -> None:
    porcelain = (
        "worktree /wt/a\n"
        "HEAD " + "4" * 40 + "\n"
        "branch refs/heads/feature/a\n"
        "locked on a removable drive\n"
        "\n"
        "worktree /wt/b\n"
        "HEAD " + "5" * 40 + "\n"
        "detached\n"
        "locked\n"
        "prunable gitdir file points to non-existent location\n"
    )
    first, second = parse_worktrees(porcelain)
    assert first["locked"] == "on a removable drive"
    assert second["locked"] is True
    assert second["prunable"] == "gitdir file points to non-existent location"


def test_parse_worktrees_empty_input() -> None:
    assert parse_worktrees("") == []


# --------------------------------------------------------------------------
# decide() -- pending worktrees
# --------------------------------------------------------------------------


def pending_worktrees(*branches: str) -> list[dict[str, Any]]:
    """The light ``worktrees_pending`` records that ``state`` carries."""
    return [{"branch": name, "path": f"/wt/{name}", "dirty_count": 0} for name in branches]


def test_rule_15b_two_pending_worktrees_flag() -> None:
    state = base_state(
        branch="main", on_main=True, worktrees_pending=pending_worktrees("feature/a", "feature/b")
    )
    result = decide(state)
    assert result["action"] == "flag_worktrees_pending"
    assert "feature/a" in result["reason"]
    assert "feature/b" in result["reason"]
    assert "/roadgit:integrate" in result["reason"]
    assert result["needs_confirm"] is False


def test_one_pending_worktree_is_left_to_the_ordinary_path() -> None:
    state = base_state(branch="main", on_main=True, worktrees_pending=pending_worktrees("feature/a"))
    assert decide(state)["action"] == "clean"


def test_own_open_pr_beats_pending_worktrees() -> None:
    state = base_state(
        ahead_of_main=1,
        pr=make_pr(),
        worktrees_pending=pending_worktrees("feature/a", "feature/b"),
    )
    assert decide(state)["action"] == "ask_merge"


def test_pending_worktrees_beat_multiple_open_prs() -> None:
    prs = [make_pr(number=3, head="feature/a"), make_pr(number=4, head="feature/b")]
    state = base_state(
        branch="main",
        on_main=True,
        open_prs=prs,
        worktrees_pending=pending_worktrees("feature/a", "feature/b"),
    )
    assert decide(state)["action"] == "flag_worktrees_pending"


def test_dirty_beats_pending_worktrees() -> None:
    state = base_state(dirty=["a.py"], worktrees_pending=pending_worktrees("feature/a", "feature/b"))
    assert decide(state)["action"] == "commit_push"


def test_risky_beats_pending_worktrees() -> None:
    state = base_state(
        dirty=[".env"],
        risky_paths=[".env"],
        worktrees_pending=pending_worktrees("feature/a", "feature/b"),
    )
    assert decide(state)["action"] == "flag_risky_files"


# --------------------------------------------------------------------------
# worktrees -- end to end
# --------------------------------------------------------------------------


def _with_worktrees(tmp_path: Path, shared: bool = False) -> Path:
    """A repo plus two linked worktrees, each one commit ahead of main.

    ``shared`` makes both branches edit the same file, so a merge conflicts.
    """
    repo = tmp_path / "repo"
    _init(repo)
    _commit(repo, "shared.txt", "base\n", "Add shared")
    _git(repo, "worktree", "add", "-b", "feature/a", str(tmp_path / "wt-a"))
    _git(repo, "worktree", "add", "-b", "feature/b", str(tmp_path / "wt-b"))
    name_a, name_b = ("shared.txt", "shared.txt") if shared else ("a.txt", "b.txt")
    _commit(tmp_path / "wt-a", name_a, "from a\n", "Add a")
    _commit(tmp_path / "wt-b", name_b, "from b\n", "Add b")
    return repo


def _resolved(paths: list[str]) -> set[Path]:
    return {Path(path).resolve() for path in paths}


@needs_git
def test_worktrees_lists_both_pending_branches(tmp_path: Path) -> None:
    repo = _with_worktrees(tmp_path)

    result = _probe(repo, "worktrees")
    assert result["main_branch"] == "main"
    assert result["branch"] == "main"
    assert result["clean"] is True
    assert result["on_integration_branch"] is False
    assert sorted(result["pending"]) == ["feature/a", "feature/b"]
    assert result["blocked"] == []
    assert result["removable"] == []

    primary = result["worktrees"][0]
    assert primary["is_primary"] is True
    assert primary["is_current"] is True
    assert primary["pending"] is False

    linked = {entry["branch"]: entry for entry in result["worktrees"] if entry["pending"]}
    assert linked["feature/a"]["ahead_of_trunk"] == 1
    assert linked["feature/a"]["changed_files"] == ["a.txt"]
    assert linked["feature/a"]["preview"] == {"clean": True, "conflicts": []}
    assert linked["feature/b"]["merged_into_trunk"] is False
    assert linked["feature/b"]["merged_into_head"] is False

    state = _probe(repo, "state")
    assert [entry["branch"] for entry in state["worktrees_pending"]] == [
        "feature/a",
        "feature/b",
    ]
    assert state["next"]["action"] == "flag_worktrees_pending"


@needs_git
def test_worktrees_dirty_worktree_is_blocked(tmp_path: Path) -> None:
    repo = _with_worktrees(tmp_path)
    (tmp_path / "wt-a" / "scratch.txt").write_text("uncommitted\n", encoding="utf-8")

    result = _probe(repo, "worktrees")
    assert result["blocked"] == ["feature/a"]
    entry = next(item for item in result["worktrees"] if item["branch"] == "feature/a")
    assert entry["dirty_count"] == 1


@needs_git
def test_worktrees_preview_names_the_conflicting_file(tmp_path: Path) -> None:
    repo = _with_worktrees(tmp_path, shared=True)
    _git(repo, "checkout", "-b", "feature/integrate-x")
    _git(repo, "merge", "--no-ff", "-m", "Merge feature/a", "feature/a")

    result = _probe(repo, "worktrees")
    assert result["on_integration_branch"] is True
    assert result["pending"] == ["feature/b"]
    entry = next(item for item in result["worktrees"] if item["branch"] == "feature/b")
    assert entry["preview"]["clean"] is False
    assert entry["preview"]["conflicts"] == ["shared.txt"]
    assert entry["changed_files"] == ["shared.txt"]
    merged = next(item for item in result["worktrees"] if item["branch"] == "feature/a")
    assert merged["merged_into_head"] is True
    assert merged["preview"] is None
    assert merged["changed_files"] is None


@needs_git
def test_worktrees_pending_clears_on_the_integration_branch(tmp_path: Path) -> None:
    repo = _with_worktrees(tmp_path)
    _git(repo, "checkout", "-b", "feature/integrate-x")
    _git(repo, "merge", "--no-ff", "-m", "Merge feature/a", "feature/a")
    _git(repo, "merge", "--no-ff", "-m", "Merge feature/b", "feature/b")

    result = _probe(repo, "worktrees")
    assert result["on_integration_branch"] is True
    assert result["pending"] == []
    assert result["blocked"] == []
    # Merged into HEAD only; main does not have them yet, so nothing is collapsible.
    assert result["removable"] == []
    assert _probe(repo, "state")["worktrees_pending"] == []


@needs_git
def test_worktrees_removable_after_main_contains_them(tmp_path: Path) -> None:
    repo = _with_worktrees(tmp_path)
    _git(repo, "merge", "--no-ff", "-m", "Merge feature/a", "feature/a")
    _git(repo, "merge", "--no-ff", "-m", "Merge feature/b", "feature/b")

    result = _probe(repo, "worktrees")
    assert result["pending"] == []
    assert _resolved(result["removable"]) == {
        (tmp_path / "wt-a").resolve(),
        (tmp_path / "wt-b").resolve(),
    }
    assert repo.resolve() not in _resolved(result["removable"])
    assert _probe(repo, "state")["next"]["action"] == "clean"


@needs_git
def test_worktrees_dirty_merged_worktree_is_not_removable(tmp_path: Path) -> None:
    repo = _with_worktrees(tmp_path)
    _git(repo, "merge", "--no-ff", "-m", "Merge feature/a", "feature/a")
    _git(repo, "merge", "--no-ff", "-m", "Merge feature/b", "feature/b")
    (tmp_path / "wt-a" / "scratch.txt").write_text("uncommitted\n", encoding="utf-8")

    result = _probe(repo, "worktrees")
    assert _resolved(result["removable"]) == {(tmp_path / "wt-b").resolve()}


@needs_git
def test_worktrees_main_in_a_linked_worktree_is_never_removable(tmp_path: Path) -> None:
    """The primary checkout can sit on a feature branch while main lives in a linked tree."""
    repo = _with_worktrees(tmp_path)
    _git(repo, "checkout", "-b", "feature/primary")
    _git(repo, "worktree", "add", str(tmp_path / "wt-main"), "main")

    result = _probe(repo, "worktrees")
    assert (tmp_path / "wt-main").resolve() not in _resolved(result["removable"])
    assert "main" not in result["pending"]


@needs_git
def test_worktrees_run_from_a_linked_worktree_never_offers_the_primary(tmp_path: Path) -> None:
    repo = _with_worktrees(tmp_path)
    _git(repo, "merge", "--no-ff", "-m", "Merge feature/a", "feature/a")
    _git(repo, "merge", "--no-ff", "-m", "Merge feature/b", "feature/b")
    _git(repo, "checkout", "-b", "feature/parked")

    result = _probe(tmp_path / "wt-a", "worktrees")
    removable = _resolved(result["removable"])
    assert repo.resolve() not in removable
    assert (tmp_path / "wt-a").resolve() not in removable
    assert removable == {(tmp_path / "wt-b").resolve()}


@needs_git
def test_worktrees_integrated_branches_stop_being_pending_back_on_main(tmp_path: Path) -> None:
    """Once an integration branch holds them, main must not send the user back to integrate."""
    repo = _with_worktrees(tmp_path)
    _git(repo, "checkout", "-b", "feature/integrate-x")
    _git(repo, "merge", "--no-ff", "-m", "Merge feature/a", "feature/a")
    _git(repo, "merge", "--no-ff", "-m", "Merge feature/b", "feature/b")
    _git(repo, "checkout", "main")

    result = _probe(repo, "worktrees")
    assert result["pending"] == []
    assert result["integration_branches"] == ["feature/integrate-x"]
    assert result["removable"] == []
    by_branch = {entry["branch"]: entry for entry in result["worktrees"]}
    assert by_branch["feature/a"]["integrated_in"] == "feature/integrate-x"
    state = _probe(repo, "state")
    assert state["worktrees_pending"] == []
    assert state["next"]["action"] != "flag_worktrees_pending"


@needs_git
def test_worktrees_changed_files_unquotes_non_ascii_paths(tmp_path: Path) -> None:
    repo = _with_worktrees(tmp_path)
    _commit(tmp_path / "wt-a", "café.txt", "latte\n", "Add cafe")

    result = _probe(repo, "worktrees")
    by_branch = {entry["branch"]: entry for entry in result["worktrees"]}
    assert "café.txt" in by_branch["feature/a"]["changed_files"]


@needs_git
def test_worktrees_measure_slices_against_the_configured_trunk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITSTATE_NO_GH", "1")
    monkeypatch.setenv("GITSTATE_NO_FETCH", "1")
    repo = tmp_path / "repo"
    _init(repo)
    _commit(repo, "README.md", "hello\n", "Add readme")
    _git(repo, "checkout", "-b", "dev")
    _commit(repo, "dev.txt", "dev\n", "Add dev work")
    _git(repo, "config", "roadmap.trunk", "dev")
    _git(repo, "worktree", "add", "-b", "feature/a", str(tmp_path / "wt-a"), "dev")
    _commit(tmp_path / "wt-a", "a.txt", "a\n", "Add a")
    _git(repo, "worktree", "add", str(tmp_path / "wt-main"), "main")

    result = gather_worktrees(repo)
    assert result["trunk"] == "dev"
    assert result["trunk_configured"] is True
    assert result["main_branch"] == "main"
    assert result["on_trunk"] is True
    assert result["pending"] == ["feature/a"]
    by_branch = {entry["branch"]: entry for entry in result["worktrees"]}
    # One commit ahead of dev; against main it would be two.
    assert by_branch["feature/a"]["ahead_of_trunk"] == 1
    assert by_branch["feature/a"]["changed_files"] == ["a.txt"]
    assert by_branch["main"]["candidate"] is False
    assert by_branch["main"]["pending"] is False

    _git(repo, "merge", "--no-ff", "-m", "Merge feature/a", "feature/a")
    contains = _git(repo, "branch", "--contains", "feature/a", "--format=%(refname:short)")
    assert "main" not in contains.splitlines()

    result = gather_worktrees(repo)
    assert result["pending"] == []
    by_branch = {entry["branch"]: entry for entry in result["worktrees"]}
    assert by_branch["feature/a"]["merged_into_trunk"] is True
    # main is an ancestor of dev, but a tree on main is never collapsible.
    assert _resolved(result["removable"]) == {(tmp_path / "wt-a").resolve()}
    assert gather_state(repo)["worktrees_pending"] == []


# --------------------------------------------------------------------------
# worktrees --approved: integrate Phase B (collapse) removes only the approved intersection
# --------------------------------------------------------------------------


def test_removable_approved_is_the_intersection() -> None:
    probe = {"removable": ["C:/w/a", "C:/w/b", "C:/w/c"]}
    assert removable_approved(probe, ["C:/w/c", "C:/w/a", "C:/w/x"]) == ["C:/w/a", "C:/w/c"]


def test_removable_approved_drops_a_path_no_longer_removable() -> None:
    assert removable_approved({"removable": ["C:/w/b"]}, ["C:/w/a", "C:/w/b"]) == ["C:/w/b"]


def test_removable_approved_with_no_approval_removes_nothing() -> None:
    assert removable_approved({"removable": ["C:/w/a"]}, []) == []


def test_newly_removable_lists_paths_not_asked_about() -> None:
    assert newly_removable({"removable": ["C:/w/a", "C:/w/d"]}, ["C:/w/a"]) == ["C:/w/d"]


def test_removable_approved_matches_spelling_variants() -> None:
    assert removable_approved({"removable": ["C:/w/a"]}, ["C:/w/a/"]) == ["C:/w/a"]
    assert removable_approved({"removable": ["C:/w/a"]}, ["C:/w/ab"]) == []
    if os.name == "nt":
        assert removable_approved({"removable": ["C:/w/a"]}, ["c:\\W\\A"]) == ["C:/w/a"]



def test_removable_approved_matches_relative_spellings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "proj"
    repo.mkdir()
    monkeypatch.chdir(repo)
    sibling = str(tmp_path / "proj-api")
    probe = {"removable": [sibling]}
    assert removable_approved(probe, ["../proj-api"]) == [sibling]
    assert newly_removable(probe, ["../proj-api"]) == []
    assert removable_approved(probe, ["../proj-ui"]) == []
    assert newly_removable(probe, ["../proj-ui"]) == [sibling]

@needs_git
def test_worktrees_approved_flag_splits_remove_and_new(tmp_path: Path) -> None:
    repo = _with_worktrees(tmp_path)
    _git(repo, "merge", "--no-ff", "-m", "Merge feature/a", "feature/a")
    _git(repo, "merge", "--no-ff", "-m", "Merge feature/b", "feature/b")

    result = _probe(repo, "worktrees", "--approved", str(tmp_path / "wt-a"))
    assert _resolved(result["approved_removal"]["remove"]) == {(tmp_path / "wt-a").resolve()}
    assert _resolved(result["approved_removal"]["new"]) == {(tmp_path / "wt-b").resolve()}
    assert "approved_removal" not in _probe(repo, "worktrees")


def test_integrate_skill_removes_only_the_approved_intersection() -> None:
    text = (SCRIPT.parents[1] / "skills" / "integrate" / "SKILL.md").read_text(encoding="utf-8")
    assert "worktrees --approved" in text and "approved_removal.remove" in text
    assert "new question" in text
    assert "then `git worktree prune`" not in text
    manifest = SCRIPT.parents[1] / ".claude-plugin" / "plugin.json"
    listing = json.loads(manifest.read_text(encoding="utf-8"))["description"]
    assert "merge when you say yes" in listing and "parallel worktree branches" in listing
    assert "once main has the work" not in listing
