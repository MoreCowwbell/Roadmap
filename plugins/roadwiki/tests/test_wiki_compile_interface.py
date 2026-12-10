"""wiki_compile's `interface`: a component page's `## Provides` and `## Consumes` sections are
cumulative, one bullet per source author, on real temporary wikis.

The first test is the case seen in acceptance step 1: three slices changed one component on
one day, and the old rule (each interface block replaces both sections wholesale) kept only
the last note in queue order.
"""

from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN / "scripts"))

import wiki_compile as cc  # noqa: E402
import wiki_lint as wl  # noqa: E402

PAGE_HEAD = """---
title: "tally-cli"
kind: component
tags: [tally, cli]
provenance: repo
trust: {trust}
verified: 2026-11-15
scope: project
repo: trial
---
TLDR: The tally command-line counter.

**Current verdict: works · confidence: high**

## Findings

| Question | Verdict | Confidence | Source |
|---|---|---|---|
"""


def make_page(wiki: Path, tail: str = "", trust: str = "auto") -> Path:
    page = wiki / "entities" / "tally-cli.md"
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(PAGE_HEAD.format(trust=trust) + tail, encoding="utf-8")
    return page


def make_note(wiki: Path, author: str, slug: str, provides: str, consumes: str,
              date: str = "2026-11-15", as_of: str | None = None,
              component: str = "[[tally-cli]]", folder: str = "raw") -> Path:
    path = wiki / folder / f"{date}-{author}-{slug}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"---\ndate: {date}\nauthor: {author}\nrepo: trial\nfocus: \"{slug}\"\n---\n"
        f"# Note — {slug}\n\nTLDR: {author} shipped.\n\n## Interface\n```yaml\n"
        f"type: interface\ncomponent: \"{component}\"\nprovides: {provides}\n"
        f"consumes: {consumes}\nas_of: {as_of or date}\n```\n", encoding="utf-8")
    return path


def run(wiki: Path, page: Path, note: Path) -> int:
    return cc.main(["--wiki", str(wiki), "interface", str(page), "--note", str(note)])


def section(page: Path, name: str) -> list[str]:
    """The non-blank lines of one `## <name>` section."""
    text = page.read_text(encoding="utf-8")
    lines = text.split(f"\n## {name}\n", 1)[1].split("\n## ", 1)[0].splitlines()
    return [ln for ln in lines if ln.strip()]


def bullet(text: str, author: str, slug: str, as_of: str = "2026-11-15",
           date: str = "2026-11-15") -> str:
    return f"- {text} — as of {as_of}, from [[{date}-{author}-{slug}]] ({author})"


def test_three_slices_same_day_keep_all_three_entries(tmp_path: Path) -> None:
    page = make_page(tmp_path)
    make_note(tmp_path, "json-flag", "shipped", '"flag `--json`; {\\"command\\": \\"<name>\\"}"',
              '"COMMANDS, top_words and args.n"')
    make_note(tmp_path, "chars-command", "shipped", '"count_chars(text: str) -> int; COMMANDS[\\"chars\\"]"',
              '"nothing new"')
    make_note(tmp_path, "top-command", "shipped", '"top_words(text, n) | `top <N> <file>`"',
              '"COMMANDS and count_chars"')
    queue = cc.list_raw(tmp_path)
    assert [p.name.split("-shipped")[0][11:] for p in queue] == [
        "chars-command", "json-flag", "top-command"], "same-day notes queue by author name"
    for note in queue:
        assert run(tmp_path, page, note) == 0
    assert section(page, "Provides") == [
        bullet('count_chars(text: str) -> int; COMMANDS["chars"]', "chars-command", "shipped"),
        bullet('flag `--json`; {"command": "<name>"}', "json-flag", "shipped"),
        bullet("top_words(text, n) | `top <N> <file>`", "top-command", "shipped"),
    ]
    assert section(page, "Consumes") == [
        bullet("nothing new", "chars-command", "shipped"),
        bullet("COMMANDS, top_words and args.n", "json-flag", "shipped"),
        bullet("COMMANDS and count_chars", "top-command", "shipped"),
    ]
    before = page.read_text(encoding="utf-8")
    for note in reversed(queue):
        assert run(tmp_path, page, note) == 0
    assert page.read_text(encoding="utf-8") == before, "order-independent and idempotent"
    assert "## Findings" in before and before.endswith(")\n")


def test_entries_order_by_as_of_then_author(tmp_path: Path) -> None:
    page = make_page(tmp_path)
    late = make_note(tmp_path, "alpha", "late", '"a"', '""', as_of="2026-11-20")
    early = make_note(tmp_path, "zulu", "early", '"z"', '""', as_of="2026-11-10")
    for note in (late, early):
        assert run(tmp_path, page, note) == 0
    assert [ln.rsplit("(", 1)[1] for ln in section(page, "Provides")] == ["zulu)", "alpha)"]
    assert section(page, "Consumes") == []


def test_same_author_renote_replaces_only_its_own_entry(tmp_path: Path) -> None:
    page = make_page(tmp_path)
    first = make_note(tmp_path, "top-command", "shipped", '"top v1"', '"chars v1"')
    other = make_note(tmp_path, "json-flag", "shipped", '"json"', '"top v1"')
    for note in (first, other):
        assert run(tmp_path, page, note) == 0
    again = make_note(tmp_path, "top-command", "fixup", '"top v2"', '"chars v2"',
                      date="2026-11-16")
    assert run(tmp_path, page, again) == 0
    assert section(page, "Provides") == [
        bullet("json", "json-flag", "shipped"),
        bullet("top v2", "top-command", "fixup", as_of="2026-11-16", date="2026-11-16"),
    ]
    assert section(page, "Consumes") == [
        bullet("top v1", "json-flag", "shipped"),
        bullet("chars v2", "top-command", "fixup", as_of="2026-11-16", date="2026-11-16"),
    ]


OLD_FORMAT = """
## Provides
tally.counts.top_words(text: str, n: int) -> list[tuple[str, int]]; CLI `python -m tally top <N> <file>`

as of 2026-11-15, from [[2026-11-15-top-command-top-command-shipped]]

## Consumes
COMMANDS and count_chars from the chars-command slice

as of 2026-11-15, from [[2026-11-15-top-command-top-command-shipped]]
"""


def test_old_format_section_is_converted_without_losing_text(tmp_path: Path) -> None:
    page = make_page(tmp_path, OLD_FORMAT)
    make_note(tmp_path, "top-command", "top-command-shipped", '"x"', '"y"', folder="raw/archive")
    note = make_note(tmp_path, "chars-command", "shipped", '"count_chars"', '"nothing new"')
    assert run(tmp_path, page, note) == 0
    old = "[[2026-11-15-top-command-top-command-shipped]] (top-command)"
    assert section(page, "Provides") == [
        bullet("count_chars", "chars-command", "shipped"),
        "- tally.counts.top_words(text: str, n: int) -> list[tuple[str, int]]; CLI "
        f"`python -m tally top <N> <file>` — as of 2026-11-15, from {old}",
    ]
    assert section(page, "Consumes") == [
        bullet("nothing new", "chars-command", "shipped"),
        f"- COMMANDS and count_chars from the chars-command slice — as of 2026-11-15, from {old}",
    ]


def test_old_format_without_an_exact_author_becomes_earlier(tmp_path: Path) -> None:
    page = make_page(tmp_path, OLD_FORMAT + "\nA stray hand-written line.\n")
    note = make_note(tmp_path, "chars-command", "shipped", '"count_chars"', '""')
    assert run(tmp_path, page, note) == 0
    provides = section(page, "Provides")
    assert provides[0] == bullet("count_chars", "chars-command", "shipped")
    assert provides[1].endswith("— as of 2026-11-15, from "
                                "[[2026-11-15-top-command-top-command-shipped]] (earlier)")
    consumes = section(page, "Consumes")
    assert len(consumes) == 1 and consumes[0].endswith("(earlier)")
    assert "COMMANDS and count_chars from the chars-command slice" in consumes[0]
    assert "A stray hand-written line." in consumes[0], "no text is ever dropped"


def test_empty_consumes_removes_only_that_authors_bullet(tmp_path: Path) -> None:
    page = make_page(tmp_path)
    for author in ("chars-command", "top-command"):
        assert run(tmp_path, page, make_note(tmp_path, author, "shipped",
                                             f'"{author} api"', f'"{author} needs"')) == 0
    again = make_note(tmp_path, "top-command", "trim", '"top api v2"', '""', date="2026-11-16")
    assert run(tmp_path, page, again) == 0
    assert section(page, "Consumes") == [bullet("chars-command needs", "chars-command", "shipped")]
    assert len(section(page, "Provides")) == 2


def test_a_reviewed_entry_is_never_overwritten(tmp_path: Path) -> None:
    page = make_page(tmp_path, trust="reviewed")
    first = make_note(tmp_path, "top-command", "shipped", '"top"', '"chars"')
    assert run(tmp_path, page, first) == 0, "adding a new author's entry changes no reviewed text"
    before = page.read_text(encoding="utf-8")
    again = make_note(tmp_path, "top-command", "fixup", '"top v2"', '"chars"', date="2026-11-16")
    assert run(tmp_path, page, again) == 1
    assert page.read_text(encoding="utf-8") == before


def test_no_block_for_this_component_is_an_error(tmp_path: Path) -> None:
    page = make_page(tmp_path)
    note = make_note(tmp_path, "top-command", "shipped", '"x"', '"y"', component="[[other]]")
    before = page.read_text(encoding="utf-8")
    assert run(tmp_path, page, note) == 1
    assert page.read_text(encoding="utf-8") == before


def test_merged_page_passes_lint(tmp_path: Path) -> None:
    page = make_page(tmp_path)
    for author in ("chars-command", "json-flag"):
        note = make_note(tmp_path, author, "shipped", f'"{author} api"', '"none"')
        src = tmp_path / "sources" / note.name
        src.parent.mkdir(exist_ok=True)
        src.write_text("---\ntitle: s\n---\nTLDR: s\n", encoding="utf-8")
        assert run(tmp_path, page, note) == 0
    errors: list[str] = []
    names = {page.stem} | {p.stem for p in (tmp_path / "sources").glob("*.md")}
    wl.check_page("entities/tally-cli.md", page.read_text(encoding="utf-8"), names,
                  wl.PROJECT_KINDS, wl.PROJECT_REQUIRED, dt.date(2026, 11, 15), errors, [])
    assert errors == []


@pytest.mark.parametrize("raw,value", [
    ('"a \\"b\\" c"  # comment', 'a "b" c'),
    ('"back\\\\slash"', "back\\slash"),
    ("'it''s'", "it's"),
    ("plain text # comment", "plain text"),
    ('""', ""),
])
def test_scalar_unescapes_yaml_quoting(raw: str, value: str) -> None:
    assert cc.yaml_scalar(raw) == value


@pytest.mark.parametrize("provides,text", [
    ("|\n  line one\n  line two", "line one line two"),
    (">-\n  folded\n  text", "folded text"),
    ("\n  - tally.counts.a\n  - \"tally.counts.b\"", "tally.counts.a; tally.counts.b"),
    ("\n- top-level a\n- top-level b", "top-level a; top-level b"),
    ('"a quoted value wrapped\n  over two lines"', "a quoted value wrapped over two lines"),
])
def test_multi_line_values_are_folded_never_truncated(tmp_path: Path, provides: str,
                                                      text: str) -> None:
    page = make_page(tmp_path)
    note = make_note(tmp_path, "top-command", "shipped", provides, '"c"')
    assert not cc.validate(note), "validate accepts these shapes"
    assert run(tmp_path, page, note) == 0
    assert section(page, "Provides") == [bullet(text, "top-command", "shipped")]


def test_unknown_value_keeps_that_authors_bullet(tmp_path: Path) -> None:
    page = make_page(tmp_path)
    assert run(tmp_path, page, make_note(tmp_path, "top-command", "shipped", '"api"', '"needs"')) == 0
    again = make_note(tmp_path, "top-command", "fixup", '"api v2"', "?", date="2026-11-16")
    assert run(tmp_path, page, again) == 0
    assert section(page, "Consumes") == [bullet("needs", "top-command", "shipped")]
    assert section(page, "Provides") == [
        bullet("api v2", "top-command", "fixup", as_of="2026-11-16", date="2026-11-16")]
