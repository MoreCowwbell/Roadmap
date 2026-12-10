#!/usr/bin/env python3
"""Mechanical half of /roadwiki:compile for a repo-local wiki (docs/wiki/). Stdlib only.

The Librarian (the compile skill) writes prose; this script does everything
that must be exact: list raw notes oldest first, validate a note's shape
before it is filed, archive it with a collision-safe name, rebuild index.md
from page frontmatter, append log lines, and hold the single-writer lock.
See templates/wiki/schema.md for the note and page formats.
"""
from __future__ import annotations

import argparse
import datetime as dt
import difflib
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

FM_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.S)
BLOCK_RE = re.compile(r"```ya?ml[ \t]*\n(.*?)```", re.S)
LINK_RE = re.compile(r"\[\[([^\]|#]+)")
NAME_RE = re.compile(r"\d{4}-\d{2}-\d{2}-[a-z0-9][a-z0-9-]*\.md$")
RAW_KEYS = {"date", "author", "repo", "focus"}
# Spine fields per block type; vocabularies fixed; `metrics` free-form.
# `?` and null are legal raw values — the Librarian resolves them — so only a
# non-empty value is checked against a vocabulary.
SPINE = {
    "result": ["subject", "question", "conclusion", "verdict", "confidence",
               "metrics", "data", "evidence", "as_of"],
    "lesson": ["subject", "lesson", "applies_when", "data", "evidence",
               "as_of"],
    "decision": ["subject", "decision", "rationale", "alternatives", "as_of"],
    # What a dependent slice reads before it is planned: exports and needs.
    "interface": ["component", "provides", "consumes", "as_of"],
}
BLOCK_VOCAB = {
    "verdict": {"works", "works-conditional", "inconclusive", "fails"},
    "confidence": {"low", "medium", "high"},
}
UNKNOWN = {"", "?", "null", "~"}
# A block whose every content field is one of these says nothing: an unused
# template block left in place. The anchor (subject/component) names what the
# block is about, not what it found, so it does not count as content.
EMPTY_VALUES = UNKNOWN | {"{}", "[]"}
PLACEHOLDER_RE = re.compile(r"\A<[^<>]*>\Z")
ANCHOR_FIELDS = {"subject", "component", "as_of"}
PAGE_DIRS = ("entities", "concepts", "analyses", "sources")
SECTIONS = [("Components", "entities", "component"),
            ("Decisions", "entities", "decision"),
            ("Dependencies", "entities", "dependency"),
            ("Concepts", "concepts", None),
            ("Analyses", "analyses", None),
            ("Sources", "sources", None)]
LOCK_NAME = "roadwiki-compile.lock"
LOCK_MAX_AGE = 3600
# Set by lock() when it replaced a stale or corrupt lock, else None; the CLI
# prints it so a takeover is never silent. Kept out of lock()'s return value
# so the (token, reason) contract stays unchanged.
LAST_TAKEOVER: str | None = None
DATE_PREFIX_RE = re.compile(r"\A(\d{4}-\d{2}-\d{2})")
SUFFIX_RE = re.compile(r"\A(.*)-(\d+)\Z")


def _write(path: Path, text: str) -> None:
    """UTF-8 with LF line endings on every platform, so Windows and POSIX
    sessions produce byte-identical files and diffs stay clean."""
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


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


def parse_block(block: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in block.splitlines():
        if line[:1] in (" ", "\t", "#") or ":" not in line:
            continue
        k, v = line.split(":", 1)
        v = v.split(" #", 1)[0].strip().strip('"').strip("'")
        out[k.strip()] = v
    return out


def parse_blocks(text: str) -> list[dict[str, str]]:
    body = FM_RE.sub("", text, count=1)
    return [parse_block(b) for b in BLOCK_RE.findall(body)]


def tldr_line(text: str) -> str | None:
    body = FM_RE.sub("", text, count=1)
    first = next((ln for ln in body.splitlines()
                  if ln.strip() and not ln.startswith("#")), "")
    return first if first.lower().startswith("tldr") else None


def note_key(path: Path) -> tuple[str, int, str]:
    """Suffix-aware stem order: `x` before `x-2` before `x-10`.

    Plain name order puts `x-2.md` above `x.md` ("-" sorts before ".") and
    `x-10` above `x-2`; splitting a trailing `-<int>` off the stem fixes both.
    """
    m = SUFFIX_RE.match(path.stem)
    base, n = (m.group(1), int(m.group(2))) if m else (path.stem, 1)
    return base, n, path.as_posix()


def note_date(path: Path) -> str:
    """Frontmatter `date` if it parses, else the filename's YYYY-MM-DD, else
    a sentinel that sorts last."""
    try:
        fm = parse_frontmatter(path.read_text(encoding="utf-8-sig")) or {}
    except (OSError, UnicodeDecodeError):
        fm = {}
    m = DATE_PREFIX_RE.match(path.name)
    for cand in (fm.get("date", ""), m.group(1) if m else ""):
        try:
            return dt.date.fromisoformat(cand).isoformat()
        except ValueError:
            continue
    return "9999-99-99"


def list_raw(wiki: Path) -> list[Path]:
    """Raw notes oldest first by their stated date, never by mtime: a copy,
    checkout or sync rewrites mtimes, so they cannot order a backlog."""
    raw = wiki / "raw"
    if not raw.is_dir():
        return []
    files = [p for p in raw.glob("*.md") if p.name != "README.md"]
    return sorted(files, key=lambda p: (note_date(p), *note_key(p)))


def is_placeholder(value: str) -> bool:
    """A template placeholder left in place: `<one line...` or a whole `<...>`."""
    v = value.strip()
    return "<one line" in v or bool(PLACEHOLDER_RE.match(v))


def validate(path: Path) -> list[str]:
    """Shape check only. Returns a list of messages; empty means filable."""
    errs: list[str] = []
    if not NAME_RE.match(path.name):
        errs.append(f"filename '{path.name}' must be "
                    f"YYYY-MM-DD-<author>-<slug>.md (lowercase kebab)")
    text = path.read_text(encoding="utf-8-sig")
    fm = parse_frontmatter(text)
    if fm is None:
        return errs + ["missing frontmatter"]
    missing = RAW_KEYS - fm.keys()
    if missing:
        errs.append(f"missing frontmatter keys {sorted(missing)}")
    if is_placeholder(fm.get("focus", "")):
        errs.append("focus is still the template placeholder")
    tldr = tldr_line(text)
    if tldr is None:
        errs.append("first body line must be a 'TLDR:' line")
    elif is_placeholder(re.sub(r"^tldr:?", "", tldr, flags=re.I)):
        errs.append("first body line is still the template placeholder")
    # A yaml block with no `type:` key is a quoted snippet (a config file, an
    # API payload), not a finding: it is neither checked nor counted.
    blocks = [(i, b) for i, b in enumerate(parse_blocks(text), 1) if "type" in b]
    if not blocks:
        errs.append("no finding or decision blocks (need at least one "
                    "```yaml block with type: result | lesson | decision)")
    for i, b in blocks:
        t = b["type"]
        if t not in SPINE:
            errs.append(f"block {i}: type '{t}' not in {sorted(SPINE)}")
            continue
        for key in SPINE[t]:
            if key not in b:
                errs.append(f"block {i} ({t}): missing spine field '{key}'")
        content = [k for k in SPINE[t] if k not in ANCHOR_FIELDS]
        if all(b.get(k, "") in EMPTY_VALUES or PLACEHOLDER_RE.match(b.get(k, ""))
               for k in content):
            errs.append(f"block {i} ({t}): every field is empty — fill it or "
                        f"delete the unused block")
        for key, vocab in BLOCK_VOCAB.items():
            if key in b and b[key] not in UNKNOWN and b[key] not in vocab:
                errs.append(f"block {i} ({t}): {key} '{b[key]}' not in "
                            f"{sorted(vocab)}")
        as_of = b.get("as_of", "")
        if as_of and as_of not in UNKNOWN:
            try:
                dt.date.fromisoformat(as_of)
            except ValueError:
                errs.append(f"block {i} ({t}): as_of '{as_of}' is not "
                            f"YYYY-MM-DD")
    return errs


def archive(wiki: Path, path: Path) -> Path:
    """Move a filed raw note to raw/archive/, never overwriting."""
    raw = (wiki / "raw").resolve()
    path = path.resolve()
    if path.parent != raw:
        raise ValueError(f"{path} is not directly under {raw}")
    arch = raw / "archive"
    arch.mkdir(exist_ok=True)
    dest = arch / path.name
    n = 2
    while dest.exists():
        dest = arch / f"{path.stem}-{n}{path.suffix}"
        n += 1
    shutil.move(str(path), str(dest))
    return dest


def tldr_text(t: str) -> str:
    """A TLDR line without its `TLDR:` prefix."""
    return re.sub(r"^tldr:\s*", "", t, flags=re.I).strip()


def page_meta(p: Path) -> tuple[dict[str, str], str]:
    text = p.read_text(encoding="utf-8-sig")
    fm = parse_frontmatter(text) or {}
    t = tldr_line(text)
    hook = "(no TLDR)" if t is None else tldr_text(t).removesuffix(".")
    return fm, hook


FIND_LIMIT = 5
FIND_CUT = 200


def _verified(fm: dict[str, str]) -> str:
    """The page's `verified` date as ISO text, or "" (sorts oldest)."""
    try:
        return dt.date.fromisoformat(fm.get("verified", "")).isoformat()
    except ValueError:
        return ""


def find_pages(wiki: Path, terms: list[str], limit: int = FIND_LIMIT) -> list[str]:
    """The best-matching pages, one `[[stem]] — <TLDR>` line each, best first.

    Per distinct case-insensitive term, a page scores 2 when the term is in
    its title, tags or file name, else 1 when it is in its TLDR. Pages scoring
    0 are dropped; ties break by `verified`, newest first, then by name. Only
    page folders are searched, so raw notes and templates never match.
    """
    needles = {t.strip().lower() for t in terms if t.strip()}
    hits: list[tuple[int, str, str, str]] = []
    for folder in PAGE_DIRS:
        base = wiki / folder
        for p in base.rglob("*.md") if base.is_dir() else []:
            if p.name == "README.md":
                continue
            text = p.read_text(encoding="utf-8-sig")
            fm = parse_frontmatter(text) or {}
            t = tldr_line(text)
            tldr = "" if t is None else tldr_text(t)
            strong = " ".join((fm.get("title", ""), fm.get("tags", ""), p.stem)).lower()
            weak = tldr.lower()
            score = sum(2 if n in strong else 1 if n in weak else 0 for n in needles)
            if score:
                hits.append((score, _verified(fm), p.stem, tldr))
    hits.sort(key=lambda h: h[2])
    hits.sort(key=lambda h: (h[0], h[1]), reverse=True)   # stable: name order holds
    lines = []
    for _, _, stem, tldr in hits[:limit]:
        if len(tldr) > FIND_CUT:
            tldr = tldr[:FIND_CUT - 1].rstrip() + "…"
        lines.append(f"[[{stem}]] — {tldr or '(no TLDR)'}")
    return lines


def build_index(wiki: Path) -> str:
    """Catalogue from page frontmatter. Keeps everything above the first
    `## ` heading of the existing index (title + TLDR), regenerates the rest."""
    idx = wiki / "index.md"
    head = ""
    if idx.exists():
        existing = idx.read_text(encoding="utf-8-sig")
        cut = re.search(r"^## ", existing, re.M)
        head = existing[:cut.start()] if cut else existing
    if not head.strip():
        head = f"# {repo_name(wiki)} — Index\n\nTLDR: Catalog of every page in this wiki; compile rebuilds it, never hand-edit.\n"
    head = head.rstrip("\n") + "\n\n"
    out = [head]
    for title, folder, kind in SECTIONS:
        base = wiki / folder
        rows = []
        for p in sorted(base.rglob("*.md"), key=note_key) if base.is_dir() else []:
            if p.name == "README.md":
                continue
            fm, hook = page_meta(p)
            if kind is not None and fm.get("kind") != kind:
                continue
            suffix = " (superseded)" if fm.get("status") == "superseded" else ""
            rows.append(f"- [[{p.stem}]] — {hook}{suffix}")
        out.append(f"## {title}\n" + ("\n".join(rows) if rows else "(none yet)") + "\n\n")
    return "".join(out).rstrip("\n") + "\n"


def write_index(wiki: Path, check: bool = False) -> bool:
    idx = wiki / "index.md"
    new = build_index(wiki)
    old = idx.read_text(encoding="utf-8") if idx.exists() else ""
    if new == old:
        return True
    if check:
        sys.stdout.writelines(difflib.unified_diff(
            old.splitlines(True), new.splitlines(True), "index.md", "index.md (rebuilt)"))
        return False
    _write(idx, new)
    return False


def append_log(wiki: Path, workflow: str, subject: str,
               today: dt.date | None = None) -> str:
    """Append one line and return it. The write completes before the caller
    prints anything, so a console that cannot encode the line loses only the
    echo, never the log entry."""
    today = today or dt.date.today()
    log = wiki / "log.md"
    line = f"## [{today.isoformat()}] {workflow} | {subject}"
    if not log.exists():
        _write(log, "# Log\n\nAppend-only; one line per workflow run.\n\n")
    tail = log.read_bytes()[-1:]
    sep = "" if tail in (b"", b"\n") else "\n"
    with open(log, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(sep + line + "\n")
    return line


BRANCH_PREFIXES = ("feature/", "fix/", "refactor/")


def kebab(value: str) -> str:
    """Branch or free text → mailbox-safe kebab. `feature/login-form` → `login-form`."""
    v = value.strip().lower()
    for prefix in BRANCH_PREFIXES:
        if v.startswith(prefix):
            v = v[len(prefix):]
            break
    v = re.sub(r"[^a-z0-9]+", "-", v).strip("-")
    if not v:
        raise ValueError(f"'{value}' leaves nothing usable after sanitizing")
    return v


def newnote(wiki: Path, author: str, slug: str, date: dt.date | None = None) -> Path:
    """Create raw/<date>-<author>-<slug>.md from templates/raw-note.md, exclusively.

    O_EXCL makes two sessions racing for the same name impossible to collapse
    into one file: the loser gets EEXIST and takes the next suffix.
    """
    author, slug = kebab(author), kebab(slug)
    date = date or dt.date.today()
    tpl = wiki / "templates" / "raw-note.md"
    if not tpl.exists():
        raise FileNotFoundError(f"{tpl} missing; run /roadwiki:init or restore it")
    text = (tpl.read_text(encoding="utf-8")
            .replace("YYYY-MM-DD", date.isoformat(), 1)
            .replace("<branch-or-slice>", author)
            .replace("<slug>", slug))
    raw = wiki / "raw"
    raw.mkdir(exist_ok=True)
    base = f"{date.isoformat()}-{author}-{slug}"
    n = 1
    while True:
        name = f"{base}.md" if n == 1 else f"{base}-{n}.md"
        path = raw / name
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        except FileExistsError:
            n += 1
            continue
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        return path


def git_dirs(wiki: Path) -> tuple[Path, Path]:
    """(git-dir, git-common-dir), both absolute. Raises RuntimeError outside git."""
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--git-dir", "--git-common-dir"],
            cwd=wiki, capture_output=True, text=True, encoding="utf-8",
            check=True).stdout.split("\n")
    except (subprocess.CalledProcessError, FileNotFoundError) as exc:
        raise RuntimeError(f"{wiki} is not inside a git repository") from exc
    git_dir, common = (Path(x.strip()) for x in out[:2])
    if not git_dir.is_absolute():
        git_dir = wiki / git_dir
    if not common.is_absolute():
        common = wiki / common
    return git_dir.resolve(), common.resolve()


def repo_name(wiki: Path) -> str:
    """The main checkout's folder name: parent of the git common dir, so a
    linked worktree `<repo>/<slice>` still names `<repo>`; outside git, the
    folder two levels above docs/wiki/."""
    try:
        return git_dirs(wiki)[1].parent.name
    except RuntimeError:
        return wiki.parent.parent.name


def _git(wiki: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=wiki, capture_output=True,
                          text=True, encoding="utf-8", check=True).stdout.strip()


def trunk_branch(wiki: Path) -> tuple[str, bool]:
    """(trunk name, configured?) — `git config roadmap.trunk`, else main."""
    out = subprocess.run(["git", "config", "--get", "roadmap.trunk"], cwd=wiki,
                         capture_output=True, text=True, encoding="utf-8")
    if out.returncode == 0 and out.stdout.strip():
        return out.stdout.strip(), True
    return "main", False


def current_branch(wiki: Path) -> str:
    """The checked-out branch name; "HEAD" when detached.

    `rev-parse --abbrev-ref HEAD` prints `heads/<b>` when a tag is also named
    `<b>`, so read the symbolic ref first. When that fails (detached HEAD, or
    not a repository) fall back to rev-parse, which prints "HEAD" or raises.
    """
    out = subprocess.run(["git", "symbolic-ref", "--quiet", "HEAD"], cwd=wiki,
                         capture_output=True, text=True, encoding="utf-8")
    ref = out.stdout.strip()
    if out.returncode == 0 and ref.startswith("refs/heads/"):
        return ref[len("refs/heads/"):]
    return _git(wiki, "rev-parse", "--abbrev-ref", "HEAD")


COMPILE_BRANCH_PREFIX = "feature/wiki-compile-"


def compile_allowed_here(wiki: Path) -> str | None:
    """None when this checkout may compile, else why not.

    Compile runs only where the trunk is checked out. A linked-worktree test
    would refuse roadmap's home (`~/worktrees/<repo>/<trunk>`), which is a
    linked worktree holding the trunk. With no trunk configured, main is the
    trunk but is never committed to, so a `feature/wiki-compile-*` branch
    (which the compile skill cuts from main) also passes, letting an
    interrupted compile resume.
    """
    trunk, configured = trunk_branch(wiki)
    cur = current_branch(wiki)
    if cur == trunk:
        return None
    if not configured and cur.startswith(COMPILE_BRANCH_PREFIX):
        return None
    return (f"compile runs where the trunk is checked out ('{trunk}', from git "
            f"config roadmap.trunk or main); this checkout is on '{cur}'. "
            f"Worktree and feature-branch sessions write raw notes only; "
            f"--force overrides")


def lock_path(wiki: Path) -> Path:
    return git_dirs(wiki)[1] / LOCK_NAME


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def _parse_lock(text: str | None) -> tuple[str, float] | None:
    try:
        token, stamp = (text or "").split()
        return token, float(stamp)
    except ValueError:
        return None


def read_lock(path: Path) -> tuple[str, float] | None:
    """(token, epoch) or None when the file is missing or unparsable."""
    return _parse_lock(_read_text(path))


def _write_exclusive(path: Path, content: str) -> bool:
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(content)
    return True


LOCK_ATTEMPTS = 5


def lock(wiki: Path, force: bool = False,
         now: float | None = None) -> tuple[str | None, str | None]:
    """Take the single-writer lock: (token, None) or (None, reason).

    Lives in the git common dir so every worktree sees the same file and
    nothing under docs/wiki/ needs a gitignore entry. Creation is O_EXCL, so
    two racing compilers cannot both win. A stale, corrupt or forced lock is
    first renamed aside: the rename is atomic, so of two callers that saw the
    same stale lock only one moves it, and the other's rename fails and it
    retries the exclusive create. A caller whose rename moved a lock other
    than the one it inspected (a rival's fresh lock) puts it back and retries,
    so a takeover never discards a live lock it did not mean to replace.
    A successful takeover of a stale or corrupt lock is recorded in
    LAST_TAKEOVER.
    """
    global LAST_TAKEOVER
    LAST_TAKEOVER = None
    now = time.time() if now is None else now
    try:
        path = lock_path(wiki)
        if not force:
            why = compile_allowed_here(wiki)
            if why:
                return None, why
    except (RuntimeError, subprocess.CalledProcessError) as exc:
        return None, str(exc)
    token = f"{socket.gethostname()}:{os.getpid()}:{secrets.token_hex(4)}"
    content = f"{token} {now:.0f}\n"
    took: str | None = None
    for _ in range(LOCK_ATTEMPTS):
        if _write_exclusive(path, content):
            LAST_TAKEOVER = took
            return token, None
        seen = _read_text(path)
        if seen is None:
            continue                      # released meanwhile: create again
        held = _parse_lock(seen)
        if held is None:
            # The winner may sit between its O_EXCL create and its write;
            # an empty file then is not corrupt yet. Look once more; a lock
            # still unparsable after that is stale and is replaced.
            time.sleep(0.05)
            seen = _read_text(path)
            if seen is None:
                continue
            held = _parse_lock(seen)
        if held is not None and now - held[1] < LOCK_MAX_AGE and not force:
            return None, (f"another compile holds the lock ({path}, "
                          f"{int(now - held[1])}s old, owner {held[0]}); wait, or "
                          f"--force if you are sure it is dead")
        # stale, corrupt, or forced: move it aside atomically; one winner
        aside = path.with_suffix(f".stale.{secrets.token_hex(4)}")
        try:
            os.rename(path, aside)
        except OSError:
            continue                      # a rival moved it first: retry the create
        moved = _read_text(aside)
        if moved != seen and moved is not None:
            # We moved a lock we never inspected: a rival's fresh one. Put it
            # back with an exclusive create, which cannot clobber a lock taken
            # in the meantime (a POSIX rename back would), then retry.
            _write_exclusive(path, moved)
        elif held is None:
            took = "replaced corrupt lock"
        elif now - held[1] >= LOCK_MAX_AGE:
            took = (f"took over stale lock from {held[0]}, "
                    f"{int(now - held[1])}s old")
        aside.unlink(missing_ok=True)
    return None, f"could not take the lock at {path} after {LOCK_ATTEMPTS} attempts"


def unlock(wiki: Path, token: str) -> bool:
    """Release the lock only if we own it. True when the file was removed."""
    try:
        path = lock_path(wiki)
    except RuntimeError:
        return False
    held = read_lock(path)
    if held is None or held[0] != token:
        return False
    try:
        path.unlink()
    except FileNotFoundError:
        return False
    return True


# --- interface: cumulative `## Provides` / `## Consumes`, one bullet per author
#
# Several slices may change one component in a round. Each entry keeps its
# provenance, and a new note replaces only its own author's entry, so no
# slice's interface is lost to queue order. Entry shape (one line):
#   - <text> — as of <as_of>, from [[<sources page>]] (<author>)
# The pattern is anchored at the line end because the text may hold dashes
# and parentheses of its own.
INTERFACE_SECTIONS = ("Provides", "Consumes")
ENTRY_RE = re.compile(r"\A- (?P<text>.*) — as of (?P<as_of>[^\s,()]+)"
                      r"(?:, from \[\[(?P<source>[^\[\]]+)\]\])? \((?P<author>[^\s()]+)\)\s*\Z")
OLD_TRAILER_RE = re.compile(r"\Aas of (?P<as_of>\S+), from \[\[(?P<source>[^\[\]]+)\]\]\s*\Z")
EARLIER = "earlier"


class InterfaceError(Exception):
    """The interface merge cannot proceed; nothing was written."""


def yaml_scalar(raw: str) -> str:
    """One YAML scalar as text: a double-quoted value is unescaped (`\\"`,
    `\\\\`, `\\n` as a space), a single-quoted one takes `''` as `'`, a plain
    one drops a ` #` comment. parse_block keeps escapes verbatim, which suits
    validate but would print `\\"` on a page."""
    s = raw.strip()
    if s[:1] == '"':
        out, i = [], 1
        while i < len(s) and s[i] != '"':
            if s[i] == "\\" and i + 1 < len(s):
                i += 1
                out.append({"n": " ", "t": " "}.get(s[i], s[i]))
            else:
                out.append(s[i])
            i += 1
        return "".join(out).strip()
    if s[:1] == "'":
        out, i = [], 1
        while i < len(s):
            if s[i] == "'":
                if s[i + 1:i + 2] != "'":
                    break
                i += 1
            out.append(s[i])
            i += 1
        return "".join(out).strip()
    return s.split(" #", 1)[0].strip()


def folded_value(first: str, more: list[str]) -> str:
    """A value with its continuation lines folded into one line: a block
    scalar (`|`, `>`), a list (`- a` / `- b`, joined with `; `) or a quoted
    string wrapped over lines. Never truncated at a line break."""
    if not more:
        return yaml_scalar(first)
    if first.split(" #", 1)[0].strip() in ("|", ">", "|-", ">-", "|+", ">+"):
        return " ".join(more)
    if not first and all(m.startswith("- ") for m in more):
        return "; ".join(yaml_scalar(m[2:]) for m in more)
    return yaml_scalar(" ".join([first] + more))


def interface_blocks(text: str, component: str) -> list[dict[str, str]]:
    """The note's `interface` blocks naming `component` (a page stem)."""
    found = []
    for block in BLOCK_RE.findall(FM_RE.sub("", text, count=1)):
        b: dict[str, str] = {}
        raw: dict[str, tuple[str, list[str]]] = {}
        key = None
        for line in block.splitlines():
            if line.strip().startswith("#") or not line.strip():
                continue
            if key and (line[:1] in (" ", "\t") or line.startswith("- ")):
                raw[key][1].append(line.strip())       # continuation of a value
                continue
            if ":" not in line:
                continue
            k, v = line.split(":", 1)
            key = k.strip()
            raw[key] = (v.strip(), [])
        for k, (v, more) in raw.items():
            b[k] = folded_value(v, more)
        m = LINK_RE.search(b.get("component", ""))
        stem = (m.group(1) if m else b.get("component", "")).strip()
        if b.get("type") == "interface" and stem == component:
            found.append(b)
    return found


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _entry_line(e: dict[str, str]) -> str:
    src = f", from [[{e['source']}]]" if e.get("source") else ""
    return f"- {e['text']} — as of {e['as_of']}{src} ({e['author']})"


def _entry_key(e: dict[str, str]) -> tuple[str, str]:
    try:
        when = dt.date.fromisoformat(e["as_of"]).isoformat()
    except ValueError:
        when = "0000-00-00"               # unknown dates sort oldest
    return when, e["author"]


def _section_span(text: str, name: str) -> tuple[int, int] | None:
    """(body start, body end) of `## <name>`, or None when absent."""
    m = re.search(rf"^## {name}[ \t]*\n", text, re.M)
    if not m:
        return None
    nxt = re.search(r"^#{1,2} ", text[m.end():], re.M)
    return m.end(), m.end() + nxt.start() if nxt else len(text)


def source_author(wiki: Path, source: str) -> str | None:
    """The author of a sources page's raw note, read exactly from the
    archived note's (or the sources page's) `author:` frontmatter. A name
    `<date>-<author>-<slug>` alone cannot be split: both parts are kebab."""
    for cand in (wiki / "raw" / "archive" / f"{source}.md", wiki / "sources" / f"{source}.md"):
        try:
            fm = parse_frontmatter(cand.read_text(encoding="utf-8-sig")) or {}
        except (OSError, UnicodeDecodeError):
            continue
        author = fm.get("author", "")
        if author and source.startswith(f"{fm.get('date', source[:10])}-{author}-"):
            return author
    return None


def parse_section(wiki: Path, body: str) -> tuple[list[dict[str, str]], bool]:
    """(entries, converted?). Bullets in entry shape are read as they are;
    any other text (the old free text plus `as of …, from [[…]]` trailer, or
    a hand-written line) becomes one entry, never dropped."""
    entries: list[dict[str, str]] = []
    legacy: list[str] = []
    for line in body.splitlines():
        m = ENTRY_RE.match(line.strip())
        if m:
            entries.append({k: m.group(k) or "" for k in ("text", "as_of", "source", "author")})
        elif line.strip():
            legacy.append(line.strip())
    if not legacy:
        return entries, False
    trailer = next((OLD_TRAILER_RE.match(ln) for ln in reversed(legacy)
                    if OLD_TRAILER_RE.match(ln)), None)
    if trailer:
        legacy.remove(trailer.group(0))
    if not legacy:
        return entries, True              # a bare trailer: provenance of no text
    old = {"text": _one_line(" ".join(legacy)),
           "as_of": trailer.group("as_of") if trailer else "?",
           "source": trailer.group("source") if trailer else "",
           "author": (trailer and source_author(wiki, trailer.group("source"))) or EARLIER}
    if old["author"] in {e["author"] for e in entries}:
        old["author"] = EARLIER
    same = next((e for e in entries if e["author"] == old["author"]), None)
    if same:
        same["text"] = f"{same['text']} {old['text']}"
    else:
        entries.append(old)
    return entries, True


def merge_interface(wiki: Path, page: Path, note: Path) -> dict[str, int]:
    """Merge the note's interface block(s) for this page into its sections.

    This note's author loses every earlier entry of theirs in both sections
    and gains one per non-empty field; other authors' entries are kept as
    they are. A `trust: reviewed` page refuses any change to existing text.
    Returns the entry count per section; raises InterfaceError, writing
    nothing, when the note has no block for this page or is refused.
    """
    note_text = note.read_text(encoding="utf-8-sig")
    fm = parse_frontmatter(note_text) or {}
    author = fm.get("author", "").strip()
    if not author or author in UNKNOWN or is_placeholder(author):
        raise InterfaceError(f"{note.name}: frontmatter has no author")
    blocks = interface_blocks(note_text, page.stem)
    if not blocks:
        raise InterfaceError(f"{note.name}: no interface block names [[{page.stem}]]")
    dates = [b.get("as_of", "") for b in blocks]
    valid = sorted(d for d in dates if d not in UNKNOWN and DATE_PREFIX_RE.match(d))
    as_of = valid[-1] if valid else note_date(note)
    text = page.read_text(encoding="utf-8-sig")
    reviewed = (parse_frontmatter(text) or {}).get("trust") == "reviewed"
    counts: dict[str, int] = {}
    for name in INTERFACE_SECTIONS:
        field = name.lower()
        span = _section_span(text, name)
        entries, converted = parse_section(wiki, text[span[0]:span[1]] if span else "")
        keep = [e for e in entries if e["author"] != author]
        values = [b.get(field, "") for b in blocks]
        value = "; ".join(_one_line(v) for v in values
                          if v not in EMPTY_VALUES and not is_placeholder(v))
        new = {"text": value, "as_of": as_of, "source": note.stem, "author": author}
        mine = [new] if value else []
        own = [e for e in entries if e["author"] == author]
        if not value and all(v in UNKNOWN - {""} for v in values):
            mine = own        # `?` / null means unknown, not "nothing": keep the old bullet
        if reviewed and (converted or (own and own != mine)):
            old = "; ".join(_entry_line(e) for e in entries if converted or e["author"] == author)
            raise InterfaceError(f"{page.name} is trust: reviewed; this note would change its "
                                 f"## {name} text: {old}")
        result = sorted(keep + mine, key=_entry_key)
        counts[name] = len(result)
        body = "\n" + "".join(_entry_line(e) + "\n" for e in result) + ("\n" if result else "")
        if span:
            text = text[:span[0]] + body + text[span[1]:]
        else:
            prev = _section_span(text, "Provides") if name == "Consumes" else None
            at = prev[1] if prev else len(text)
            head = text[:at].rstrip("\n") + "\n\n"
            text = head + f"## {name}\n" + body + text[at:].lstrip("\n")
    _write(page, text.rstrip("\n") + "\n")
    return counts


def main(argv=None) -> int:
    # A Windows console or pipe defaults to cp1252, which cannot print the
    # em-dashes and arrows in log subjects and index hooks.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--wiki", type=Path, required=True,
                    help="the docs/wiki/ folder")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="raw notes oldest first, one path per line")
    v = sub.add_parser("validate", help="shape-check one raw note")
    v.add_argument("file", type=Path)
    nn = sub.add_parser("newnote", help="create a raw note from the template, exclusively")
    nn.add_argument("--author", required=True)
    nn.add_argument("--slug", required=True)
    nn.add_argument("--date", type=dt.date.fromisoformat, default=None)
    ar = sub.add_parser("archive", help="move a filed raw note to raw/archive/")
    ar.add_argument("file", type=Path)
    ix = sub.add_parser("index", help="rebuild index.md from page frontmatter")
    ix.add_argument("--check", action="store_true",
                    help="print the diff and exit 1 instead of writing")
    lg = sub.add_parser("log", help="append a log.md line")
    lg.add_argument("workflow")
    lg.add_argument("subject")
    lk = sub.add_parser("lock", help="take the single-writer compile lock")
    lk.add_argument("--force", action="store_true")
    ul = sub.add_parser("unlock", help="release the compile lock you hold")
    ul.add_argument("token")
    fd = sub.add_parser("find", help="best pages for some terms, one [[page]] — TLDR line each")
    fd.add_argument("terms", nargs="+", metavar="term")
    fd.add_argument("--limit", type=int, default=FIND_LIMIT)
    it = sub.add_parser("interface", help="merge a note's interface block into a component "
                        "page's Provides/Consumes, one bullet per author")
    it.add_argument("page", type=Path, help="the component page, e.g. entities/<stem>.md")
    it.add_argument("--note", type=Path, required=True, help="the raw note being filed")
    a = ap.parse_args(argv)
    if a.cmd == "find" and a.limit < 1:
        ap.error("--limit must be at least 1")
    wiki = a.wiki.resolve()
    if a.cmd == "list":
        for p in list_raw(wiki):
            print(p.as_posix())
        return 0
    if a.cmd == "validate":
        errs = validate(a.file.resolve())
        for e in errs:
            print(f"ERROR   {e}")
        print(f"wiki-compile validate: {len(errs)} error(s)")
        return 1 if errs else 0
    if a.cmd == "archive":
        try:
            dest = archive(wiki, a.file)
        except ValueError as exc:
            print(f"ERROR   {exc}")
            return 1
        print(dest.as_posix())
        return 0
    if a.cmd == "index":
        same = write_index(wiki, check=a.check)
        if a.check:
            print("index.md is current" if same else "index.md is stale")
            return 0 if same else 1
        print("index.md unchanged" if same else "index.md rebuilt")
        return 0
    if a.cmd == "log":
        print(append_log(wiki, a.workflow, a.subject))
        return 0
    if a.cmd == "newnote":
        try:
            path = newnote(wiki, a.author, a.slug, a.date)
        except (ValueError, FileNotFoundError) as exc:
            print(f"ERROR   {exc}")
            return 1
        print(path.as_posix())
        return 0
    if a.cmd == "lock":
        if a.force:
            try:
                held = read_lock(lock_path(wiki))
            except RuntimeError:
                held = None               # lock() reports the real error
            age = time.time() - held[1] if held else None
            if held and age < LOCK_MAX_AGE:
                print(f"WARNING replacing live lock held by {held[0]}, "
                      f"{int(age)}s old")
        token, why = lock(wiki, force=a.force)
        if token is None:
            print(f"ERROR   {why}")
            return 1
        if LAST_TAKEOVER:
            print(f"WARNING {LAST_TAKEOVER}")
        print(f"locked {lock_path(wiki).as_posix()} token={token}")
        return 0
    if a.cmd == "find":
        lines = find_pages(wiki, a.terms, a.limit)
        for line in lines:
            print(line)
        if not lines:
            print("no page matches")
        return 0
    if a.cmd == "unlock":
        if unlock(wiki, a.token):
            print("unlocked")
            return 0
        print("ERROR   no lock held by that token (nothing removed)")
        return 1
    if a.cmd == "interface":
        page = a.page if a.page.is_absolute() or a.page.exists() else wiki / a.page
        try:
            counts = merge_interface(wiki, page.resolve(), a.note.resolve())
        except (InterfaceError, OSError, UnicodeDecodeError) as exc:
            print(f"ERROR   {exc}")
            return 1
        print(f"{page.resolve().as_posix()}: " + ", ".join(
            f"{n} {k} entr{'y' if n == 1 else 'ies'}" for k, n in counts.items()))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
