"""wiki_compile's `find`: ranked page lookup by title, tags, file name and TLDR, on real
temporary wikis."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN / "scripts"))

import wiki_compile as cc  # noqa: E402


def page(wiki: Path, rel: str, tldr: str | None, title: str | None = None,
         tags: str = "[]", verified: str = "2026-01-01") -> Path:
    path = wiki / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    fm = f"---\ntitle: {title or path.stem}\ntags: {tags}\nverified: {verified}\n---\n"
    body = f"# {title or path.stem}\n\n" + (f"TLDR: {tldr}\n" if tldr is not None else "Prose.\n")
    path.write_text(fm + body, encoding="utf-8")
    return path


def stems(lines: list[str]) -> list[str]:
    return [ln.split("]]", 1)[0].removeprefix("[[") for ln in lines]


def test_more_matched_terms_rank_first(tmp_path: Path) -> None:
    page(tmp_path, "concepts/one.md", "About the lock only.")
    page(tmp_path, "concepts/two.md", "About the lock and the lease.")
    page(tmp_path, "concepts/none.md", "Nothing relevant.")
    assert stems(cc.find_pages(tmp_path, ["LOCK", "lease"])) == ["two", "one"]


def test_title_tags_and_file_name_outweigh_the_tldr(tmp_path: Path) -> None:
    page(tmp_path, "concepts/a.md", "Mentions worktree in passing.", verified="2026-12-01")
    page(tmp_path, "concepts/b.md", "Unrelated.", title="Worktree layout")
    page(tmp_path, "entities/c.md", "Unrelated.", tags="[git, worktree]")
    page(tmp_path, "analyses/worktree-cost.md", "Unrelated.")
    found = stems(cc.find_pages(tmp_path, ["worktree"], limit=10))
    assert found[-1] == "a" and set(found[:3]) == {"b", "c", "worktree-cost"}


def test_a_term_scores_once_even_when_in_title_and_tldr(tmp_path: Path) -> None:
    page(tmp_path, "concepts/x.md", "lock lock", title="lock", verified="2026-01-01")
    page(tmp_path, "concepts/y.md", "lease", title="lock", verified="2026-01-02")
    # x: lock 2 (title) = 2; y: lock 2 + lease 1 = 3; repeated terms count once.
    assert stems(cc.find_pages(tmp_path, ["lock", "lease", "Lock"])) == ["y", "x"]


def test_ties_break_by_verified_newest_first_then_name(tmp_path: Path) -> None:
    page(tmp_path, "concepts/old.md", "the lock", verified="2026-01-01")
    page(tmp_path, "concepts/new.md", "the lock", verified="2026-06-01")
    page(tmp_path, "concepts/b-same.md", "the lock", verified="2026-03-01")
    page(tmp_path, "concepts/a-same.md", "the lock", verified="2026-03-01")
    page(tmp_path, "concepts/undated.md", "the lock", verified="soon")
    assert stems(cc.find_pages(tmp_path, ["lock"])) == [
        "new", "a-same", "b-same", "old", "undated"]


def test_limit_caps_the_lines(tmp_path: Path) -> None:
    for i in range(8):
        page(tmp_path, f"concepts/p{i}.md", "the lock")
    assert len(cc.find_pages(tmp_path, ["lock"])) == 5
    assert len(cc.find_pages(tmp_path, ["lock"], limit=2)) == 2


def test_line_shape_and_the_200_character_cut(tmp_path: Path) -> None:
    long = "lock " + "x" * 300
    exact = "lock " + "y" * 195
    page(tmp_path, "concepts/long.md", long, verified="2026-02-01")
    page(tmp_path, "concepts/exact.md", exact, verified="2026-01-01")
    first, second = cc.find_pages(tmp_path, ["lock"])
    hook = first.removeprefix("[[long]] — ")
    assert hook != first and len(hook) == 200 and hook.endswith("…")
    assert hook[:-1] == long[:199]
    assert second == f"[[exact]] — {exact}"


def test_raw_notes_templates_and_readmes_are_not_searched(tmp_path: Path) -> None:
    page(tmp_path, "raw/2026-01-01-a-lock.md", "the lock")
    page(tmp_path, "raw/archive/2026-01-01-a-lock.md", "the lock")
    page(tmp_path, "templates/lock.md", "the lock")
    page(tmp_path, "concepts/README.md", "the lock")
    page(tmp_path, "entities/sub/nested.md", "the lock")
    assert stems(cc.find_pages(tmp_path, ["lock"])) == ["nested"]


def test_a_page_without_tldr_still_matches_by_title(tmp_path: Path) -> None:
    page(tmp_path, "entities/lock.md", None)
    assert cc.find_pages(tmp_path, ["lock"]) == ["[[lock]] — (no TLDR)"]


def test_cli_prints_hits_or_no_page_matches(tmp_path: Path,
                                            capsys: pytest.CaptureFixture[str]) -> None:
    page(tmp_path, "concepts/lock.md", "Single writer → one compile.")
    assert cc.main(["--wiki", str(tmp_path), "find", "nothing-here"]) == 0
    assert capsys.readouterr().out == "no page matches\n"
    assert cc.main(["--wiki", str(tmp_path), "find", "lock", "--limit", "1"]) == 0
    assert capsys.readouterr().out == "[[lock]] — Single writer → one compile.\n"


def test_cli_rejects_a_limit_below_one(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        cc.main(["--wiki", str(tmp_path), "find", "lock", "--limit", "0"])
