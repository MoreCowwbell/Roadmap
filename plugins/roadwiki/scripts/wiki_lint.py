#!/usr/bin/env python3
"""Repo wiki mechanical lint. Stdlib only. Blocking errors, advisory warnings.

Lints one repo-local docs/wiki/ (see templates/wiki/schema.md):

    python3 wiki_lint.py [PATH] [--strict]

PATH is the repo root or its docs/wiki/ folder (default: the current
directory).

Checks: frontmatter presence/keys/vocab, entity kind, decision status,
verified date, TLDR first line, wikilink resolution, sources filename
convention, duplicate page stems, index drift, raw/ queue age.
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

NON_PAGES = {"index.md", "log.md", "schema.md", "README.md"}
REQUIRED_KEYS = {"title", "tags", "provenance", "trust", "verified"}
VOCAB = {"provenance": {"repo"}, "trust": {"auto", "reviewed"}}
RAW_MAX_DAYS = 7
STALE_DAYS = 90

FM_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.S)
LINK_RE = re.compile(r"\[\[([^\]|#]+)")

# ---- a repo-local docs/wiki/ installed by /roadwiki:init
PROJECT_KINDS = {"component", "decision", "dependency"}
PROJECT_REQUIRED = REQUIRED_KEYS | {"scope", "repo"}
PROJECT_PAGE_DIRS = ("entities", "concepts", "analyses", "sources")
DECISION_STATUS = {"active", "superseded"}


def parse_frontmatter(text: str) -> dict | None:
    m = FM_RE.match(text)
    if not m:
        return None
    fm: dict[str, str] = {}
    for line in m.group(1).splitlines():
        if line[:1] in (" ", "\t", "-", "#") or ":" not in line:
            continue
        k, v = line.split(":", 1)
        fm[k.strip()] = v.strip().strip('"').strip("'")
    return fm


def check_page(rel: str, text: str, names: set[str], kinds: set[str],
               required: set[str], today: dt.date, errors: list[str],
               warnings: list[str]) -> None:
    """Every per-page check of one repo wiki page.

    `rel` is the page path relative to the linted root; `names` is the set of
    page stems wikilinks may resolve to; `kinds` the entity vocabulary;
    `required` the frontmatter keys that must be present.
    """
    fm = parse_frontmatter(text)
    if fm is None:
        errors.append(f"{rel}: missing frontmatter")
        return
    missing = required - fm.keys()
    if missing:
        errors.append(f"{rel}: missing frontmatter keys {sorted(missing)}")
    for key, vocab in VOCAB.items():
        if key in fm and fm[key] not in vocab:
            errors.append(f"{rel}: {key} '{fm[key]}' not in {sorted(vocab)}")
    is_entity = "/entities/" in f"/{rel}"
    if is_entity and fm.get("kind") not in kinds:
        errors.append(f"{rel}: kind '{fm.get('kind')}' not in {sorted(kinds)}")
    if "scope" in fm and fm["scope"] != "project":
        errors.append(f"{rel}: scope '{fm['scope']}' must be 'project'")
    if is_entity and fm.get("kind") == "decision":
        status = fm.get("status")
        if status not in DECISION_STATUS:
            errors.append(f"{rel}: decision status '{status}' not in "
                          f"{sorted(DECISION_STATUS)}")
        elif status == "superseded" and "superseded_by" not in fm:
            errors.append(f"{rel}: superseded_by is required when "
                          f"status is superseded")
        elif status == "active" and "superseded_by" in fm:
            errors.append(f"{rel}: superseded_by is not allowed while "
                          f"status is active")
    if "superseded_by" in fm:
        # The wikilink check below only sees the bracketed form; a bare
        # `superseded_by: ghost` would otherwise point nowhere silently.
        # Reported here only when the wikilink check cannot see it.
        value = fm["superseded_by"]
        stem = value.strip().strip('"').strip("'").removeprefix("[[")
        stem = re.split(r"[\]|#]", stem, maxsplit=1)[0].strip()
        if stem not in names and not LINK_RE.search(value):
            errors.append(f"{rel}: superseded_by '{value}' does not "
                          f"resolve to a page")
    if "verified" in fm:
        try:
            v = dt.date.fromisoformat(fm["verified"])
            if (today - v).days > STALE_DAYS:
                warnings.append(
                    f"{rel}: stale — verified {fm['verified']} "
                    f"(> {STALE_DAYS}d)")
        except ValueError:
            errors.append(
                f"{rel}: verified '{fm['verified']}' is not YYYY-MM-DD")
    body = FM_RE.sub("", text, count=1)
    first = next(
        (ln for ln in body.splitlines() if ln.strip()
         and not ln.startswith("#")), "")
    if not first.lower().startswith("tldr"):
        errors.append(f"{rel}: first body line must be a 'TLDR:' line")
    for target in LINK_RE.findall(text):
        if target.strip() not in names:
            errors.append(f"{rel}: broken wikilink [[{target.strip()}]]")
    if "/sources/" in f"/{rel}" and not re.match(r"\d{4}-\d{2}-\d{2}-",
                                                 Path(rel).name):
        errors.append(f"{rel}: sources filename must start YYYY-MM-DD-")


def check_duplicate_stems(pages: list[Path], root: Path, errors: list[str]) -> None:
    # Wikilinks resolve against a flat set of stems with no namespacing, so two
    # folders cannot both own `auth` or `cache` — the link would be
    # ambiguous and one page unreachable.
    stems: dict[str, list[str]] = defaultdict(list)
    for p in pages:
        stems[p.stem].append(p.relative_to(root).as_posix())
    for stem, paths in sorted(stems.items()):
        if len(paths) > 1:
            errors.append(f"duplicate page stem '{stem}': {', '.join(paths)} "
                          f"— [[{stem}]] cannot address both")


def check_index(idx: Path, label: str, actual: set[str], errors: list[str]) -> None:
    listed = {t.strip() for t in LINK_RE.findall(
        idx.read_text(encoding="utf-8"))}
    for m in sorted(actual - listed):
        errors.append(f"{label}: page not listed: {m}")
    for m in sorted(listed - actual):
        errors.append(f"{label}: listed but missing: {m}")


def check_raw_age(raw: Path, label: str, today: dt.date, warnings: list[str]) -> None:
    if not raw.exists():
        return
    for p in sorted(raw.glob("*.md")):
        if p.name == "README.md":
            continue
        age = (today - dt.date.fromtimestamp(p.stat().st_mtime)).days
        if age > RAW_MAX_DAYS:
            warnings.append(
                f"{label}/{p.name}: sitting untriaged {age}d "
                f"(> {RAW_MAX_DAYS}d)")


def expected_repo(wiki: Path) -> str:
    """The main checkout's folder name — what every page's `repo:` must equal.

    Derived from the parent of the git common dir so a linked worktree named
    `<repo>/<slice>` still reports `<repo>`; outside git, the folder two
    levels above docs/wiki/.
    """
    try:
        out = subprocess.run(["git", "rev-parse", "--git-common-dir"], cwd=wiki,
                             capture_output=True, text=True, encoding="utf-8",
                             check=True).stdout.strip()
        common = Path(out)
        if not common.is_absolute():
            common = wiki / common
        return common.resolve().parent.name
    except (subprocess.CalledProcessError, FileNotFoundError):
        return wiki.resolve().parent.parent.name


def resolve_wiki(path: Path) -> Path:
    """Accept the repo root or the wiki folder itself; fail loudly otherwise."""
    path = path.resolve()
    if (path / "index.md").exists() and (path / "entities").is_dir():
        return path
    cand = path / "docs" / "wiki"
    if (cand / "index.md").exists():
        return cand.resolve()
    raise SystemExit(f"wiki-lint: no project wiki at {path} "
                     f"(expected index.md there or under docs/wiki/)")


def project_pages(wiki: Path) -> list[Path]:
    return sorted(p for sub in PROJECT_PAGE_DIRS if (wiki / sub).is_dir()
                  for p in (wiki / sub).rglob("*.md") if p.name not in NON_PAGES)


def lint_project(wiki: Path, today: dt.date | None = None):
    """Lint one repo-local wiki (docs/wiki/). The wiki folder is the domain."""
    today = today or dt.date.today()
    errors: list[str] = []
    warnings: list[str] = []
    pages = project_pages(wiki)
    names = {p.stem for p in pages}
    repo_name = expected_repo(wiki)
    for p in pages:
        rel = p.relative_to(wiki).as_posix()
        text = p.read_text(encoding="utf-8-sig")
        check_page(rel, text, names, PROJECT_KINDS,
                   PROJECT_REQUIRED, today, errors, warnings)
        fm = parse_frontmatter(text) or {}
        if "repo" in fm and fm["repo"] != repo_name:
            errors.append(f"{rel}: repo '{fm['repo']}' must be '{repo_name}' "
                          f"(the main checkout's folder name)")
    check_duplicate_stems(pages, wiki, errors)
    check_index(wiki / "index.md", "index.md", names, errors)
    check_raw_age(wiki / "raw", "raw", today, warnings)
    return errors, warnings


def main(argv=None) -> int:
    # A Windows console or pipe defaults to cp1252, which cannot print the
    # em-dashes the messages carry.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path", nargs="?", type=Path, default=Path("."), metavar="PATH",
                    help="the repo root or its docs/wiki/ folder (default: .)")
    ap.add_argument("--strict", action="store_true", help="warnings also fail")
    a = ap.parse_args(argv)
    try:
        wiki = resolve_wiki(a.path)
    except SystemExit as exc:
        print(exc)
        return 1
    errors, warnings = lint_project(wiki)
    for e in errors:
        print(f"ERROR   {e}")
    for w in warnings:
        print(f"WARNING {w}")
    print(f"wiki-lint: {len(errors)} error(s), {len(warnings)} warning(s)")
    return 1 if errors or (a.strict and warnings) else 0


if __name__ == "__main__":
    sys.exit(main())
