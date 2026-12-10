#!/usr/bin/env python3
"""Install a repo-local mini-wiki at <repo>/docs/wiki/ and commit it.

The steps of /roadwiki:init as one callable script, so /roadmap:setup can run them on a yes:

    python3 wiki_init.py <repo> [--branch NAME] [--trailer TEXT]

Prints one JSON object on stdout. Exit 0: installed (the ``InitResult`` fields). Exit 1:
refused, ``{"error": "<message>"}``; nothing changed unless the message says so (a failed
commit is rolled back: the install, CLAUDE.md, the staging and a branch init created). Exit 2:
bad arguments.

``--branch NAME`` names the branch to commit on. Omitted: ``feature/repo-wiki`` when the
current branch is the trunk or the default branch, else the current branch. Equal to the
current branch: commit in place, the trunk included. Any other name: created with
``git switch --no-track -c NAME <start>``; a name that already exists refuses.

Never pushes, never opens a PR, never installs hooks, never uses ``--no-verify``.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from pathlib import Path

WIKI_BRANCH = "feature/repo-wiki"
COMMIT_SUBJECT = "Add repo wiki scaffold"
OPEN_MARKER = "<!-- roadwiki -->"
CLOSE_MARKER = "<!-- /roadwiki -->"
POINTER_BLOCK = (
    "<!-- roadwiki -->\n"
    "Repo wiki at `docs/wiki/`; its `CLAUDE.md` governs it. When the repo keeps a changelog,\n"
    "each of its entries gets a matching raw note at the same moment, created only with\n"
    "`python3 docs/wiki/newnote.py --author <branch-or-slice> --slug <slug>`; opening the PR is the\n"
    "second checkpoint. Worktree and feature-branch sessions write raw notes only;\n"
    "`/roadwiki:compile` runs from the trunk checkout.\n"
    "If `python3` is not found (usual on Windows), run the same command with `python`.\n"
    "<!-- /roadwiki -->\n"
)
SCRIPTS_DIR = Path(__file__).resolve().parent
BUNDLED_TEMPLATE = SCRIPTS_DIR.parent / "templates" / "wiki"
LINT_CLEAN = re.compile(r"(?<!\d)0 error\(s\)")
# Every child gets a closed stdin and this many seconds, so an interactive hook or pinentry
# fails init instead of hanging it.
SUBPROCESS_TIMEOUT = 120


class InitRefused(Exception):
    """Init stopped; the message says what happened and whether anything changed."""


@dataclass
class InitResult:
    template_source: str
    installed_paths: list[str]
    branch: str
    created_branch: bool
    commit: str
    claude_md: str
    pointer_block: str | None


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["git", "-C", str(repo), *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=SUBPROCESS_TIMEOUT,
        )
    except FileNotFoundError as exc:
        raise InitRefused("git is not on PATH; nothing changed.") from exc
    except subprocess.TimeoutExpired as exc:
        raise InitRefused(
            f"git {' '.join(args)} timed out after {SUBPROCESS_TIMEOUT}s"
            " (stdin is closed: a hook or pinentry that prompts cannot finish)."
        ) from exc


def _git_out(repo: Path, *args: str) -> str:
    """stdout of a git call that may fail; empty on failure."""
    proc = _git(repo, *args)
    return proc.stdout.strip() if proc.returncode == 0 else ""


def _git_message(proc: subprocess.CompletedProcess[str]) -> str:
    return (proc.stderr.strip() or proc.stdout.strip() or f"git exited {proc.returncode}")


# Line-ending notices git prints on add/commit; they bury a hook's own message.
_EOL_NOISE = re.compile(r"^warning: .*\b(CRLF|LF)\b|^The file will have its original line endings")


def _failure_output(proc: subprocess.CompletedProcess[str]) -> str:
    """A failed git call's last output lines, line-ending warnings dropped, so a hook's message leads."""
    lines = [
        line
        for line in f"{proc.stdout}\n{proc.stderr}".splitlines()
        if line.strip() and not _EOL_NOISE.search(line)
    ]
    return "\n".join(lines[-20:]) or f"git exited {proc.returncode}"


def find_template() -> Path:
    """The plugin's bundled template, the only source."""
    if BUNDLED_TEMPLATE.is_dir():
        return BUNDLED_TEMPLATE
    raise InitRefused("no templates/wiki found in the roadwiki plugin; nothing changed.")


def apply_pointer_block(text: str | None) -> str | None:
    """CLAUDE.md text with the pointer block written in; None when the markers are malformed."""
    if text is None:
        return POINTER_BLOCK
    opens, closes = text.count(OPEN_MARKER), text.count(CLOSE_MARKER)
    if opens == 0 and closes == 0:
        if not text.endswith("\n"):
            text += "\n"
        return text + "\n" + POINTER_BLOCK
    if opens == 1 and closes == 1:
        start, end = text.index(OPEN_MARKER), text.index(CLOSE_MARKER)
        if start < end:
            return text[:start] + POINTER_BLOCK.rstrip("\n") + text[end + len(CLOSE_MARKER):]
    return None


def _wiki_contents(wiki: Path) -> list[str]:
    """Repo-wiki-relative POSIX paths of everything under ``wiki`` (empty when absent)."""
    if not wiki.is_dir():
        return []
    return sorted(p.relative_to(wiki).as_posix() for p in wiki.rglob("*"))


def _refuse_non_empty(wiki: Path) -> None:
    entries = _wiki_contents(wiki)
    if entries:
        files = [e for e in entries if (wiki / e).is_file()] or entries
        sample = ", ".join(files[:3])
        raise InitRefused(
            f"docs/wiki/ already exists ({len(files)} files, e.g. {sample}); nothing changed. "
            "Move it aside or delete it yourself if you want a fresh install."
        )


def _repo_name(repo: Path) -> str:
    """Basename of the main checkout: the parent of the git common dir (lint's expected_repo)."""
    common = Path(_git_out(repo, "rev-parse", "--git-common-dir"))
    if not common.is_absolute():
        common = repo / common
    return common.resolve().parent.name


def _default_branch(repo: Path) -> str:
    head = _git_out(repo, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    return head.removeprefix("origin/") if head else "main"


class _Branch:
    """The branch init commits on, and the rollback that undoes it while it is still empty."""

    def __init__(self, repo: Path, name: str, original: str, start_commit: str | None) -> None:
        self.repo = repo
        self.name = name
        self.original = original
        self.start_commit = start_commit  # None: init did not create the branch

    @property
    def created(self) -> bool:
        return self.start_commit is not None

    def rollback(self) -> str:
        """Undo the branch init created, if it still holds nothing; returns a note for the report."""
        if not self.created:
            return ""
        try:
            switched = _git(self.repo, "switch", self.original)
            if switched.returncode != 0:
                return f" Could not switch back to {self.original}: {_git_message(switched)}"
            if _git_out(self.repo, "rev-parse", self.name) == self.start_commit:
                _git(self.repo, "branch", "-D", self.name)
        except InitRefused as exc:
            return f" Could not roll back branch {self.name}: {exc}"
        return ""


class _Rollback:
    """Undo what init changed after choosing the branch: only paths it created or wrote."""

    def __init__(self, repo: Path, branch: _Branch) -> None:
        self.repo = repo
        self.branch = branch
        self.docs = repo / "docs"
        self.wiki = self.docs / "wiki"
        self.docs_existed = self.docs.is_dir()
        self.wiki_existed = self.wiki.is_dir()  # empty when it exists: init refuses a non-empty one
        self.installed = False  # docs/wiki/ holds init's install
        self.claude_md: bytes | None = None  # CLAUDE.md before the pointer write; None: absent
        self.claude_md_known = False
        self.staged: list[str] = []
        self.head: str | None = None  # HEAD before the commit attempt

    def snapshot_claude_md(self) -> None:
        path = self.repo / "CLAUDE.md"
        try:
            self.claude_md = path.read_bytes() if path.is_file() else None
            self.claude_md_known = True
        except OSError:
            pass  # unreadable: the pointer write cannot change it either

    def run(self) -> str:
        """Undo; "" when everything was undone, else a note for the report."""
        if self.head is not None:
            try:
                head = _git_out(self.repo, "rev-parse", "HEAD")
            except InitRefused:
                head = ""
            if head != self.head:
                # The commit may have landed: undoing now would delete committed files.
                return f" HEAD on {self.branch.name} is now {head or 'unknown'}; left everything in place."
        notes: list[str] = []
        if self.staged:
            try:
                reset = _git(self.repo, "reset", "-q", "--", *self.staged)
                if reset.returncode != 0:
                    notes.append(f"git reset failed: {_git_message(reset)}")
            except InitRefused as exc:
                notes.append(str(exc))
        try:
            if self.installed and self.wiki.is_dir():
                shutil.rmtree(self.wiki)
            if self.wiki_existed and not self.wiki.is_dir():
                self.wiki.mkdir(parents=True)
            if not self.docs_existed and self.docs.is_dir() and not any(self.docs.iterdir()):
                self.docs.rmdir()
        except OSError as exc:
            notes.append(f"could not remove docs/wiki/: {exc}")
        if self.claude_md_known:
            path = self.repo / "CLAUDE.md"
            try:
                if self.claude_md is None:
                    path.unlink(missing_ok=True)
                elif not path.is_file() or path.read_bytes() != self.claude_md:
                    path.write_bytes(self.claude_md)
            except OSError as exc:
                notes.append(f"could not restore CLAUDE.md: {exc}")
        if notes:
            # Switching back would carry a half-undone tree onto the original branch.
            return f" Rollback incomplete on {self.branch.name}: {'; '.join(notes)}"
        return self.branch.rollback()


def _choose_branch(repo: Path, requested: str | None) -> _Branch:
    current = _git_out(repo, "symbolic-ref", "--short", "-q", "HEAD")
    if not current:
        raise InitRefused("detached HEAD; check out a branch first. Nothing changed.")
    default = _default_branch(repo)
    trunk = _git_out(repo, "config", "roadmap.trunk") or default
    if requested is None:
        requested = WIKI_BRANCH if current in (trunk, default) else current
    if requested == current:
        return _Branch(repo, current, current, None)
    has_local = _git(repo, "rev-parse", "--verify", "-q", f"refs/heads/{trunk}").returncode == 0
    start = trunk if has_local else f"origin/{trunk}"
    chosen = _Branch(repo, requested, current, _git_out(repo, "rev-parse", start))
    try:
        switched = _git(repo, "switch", "--no-track", "-c", requested, start)
    except InitRefused as exc:
        # A post-checkout hook can time out after the branch exists and is checked out.
        raise InitRefused(f"{exc}{chosen.rollback()}") from exc
    if switched.returncode != 0:
        raise InitRefused(f"git switch -c {requested} {start} failed: {_git_message(switched)} Nothing changed.")
    return chosen


def _claude_md_held(repo: Path) -> str | None:
    if _git_out(repo, "status", "--porcelain", "--", "CLAUDE.md"):
        return "held: dirty"
    if _git(repo, "check-ignore", "-q", "CLAUDE.md").returncode == 0:
        return "held: gitignored"
    return None


def _install(repo: Path, template: Path, repo_name: str, lint_env: Mapping[str, str]) -> None:
    """Steps 5-6: copy into a temp sibling, fill {{repo}}, lint, rename into docs/wiki/."""
    docs = repo / "docs"
    os.makedirs(docs, exist_ok=True)
    temp = docs / f".wiki-install-{os.getpid()}"
    wiki = docs / "wiki"
    if temp.exists():
        raise InitRefused(f"{temp.as_posix()} already exists; not deleting a folder init did not create.")
    shutil.copytree(template, temp, ignore=shutil.ignore_patterns("__pycache__"))
    try:
        (temp / "CLAUDE-wiki.md").rename(temp / "CLAUDE.md")
        for md in temp.rglob("*.md"):
            raw = md.read_bytes()
            if b"{{repo}}" in raw:
                md.write_bytes(raw.replace(b"{{repo}}", repo_name.encode("utf-8")))
        try:
            lint = subprocess.run(
                [sys.executable, str(temp / "lint.py")],
                cwd=str(repo),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=dict(lint_env),
                timeout=SUBPROCESS_TIMEOUT,
            )
        except subprocess.TimeoutExpired as exc:
            raise InitRefused(f"template lint timed out after {SUBPROCESS_TIMEOUT}s, nothing installed.") from exc
        output = (lint.stdout + lint.stderr).strip()
        if lint.returncode != 0 or not LINT_CLEAN.search(output):
            raise InitRefused(f"template lint failed, nothing installed: {output}")
        if wiki.is_dir():
            if any(wiki.iterdir()):
                _refuse_non_empty(wiki)
            os.rmdir(wiki)
        os.rename(temp, wiki)
    except BaseException:
        shutil.rmtree(temp, ignore_errors=True)
        raise


def _write_pointer(repo: Path) -> bool:
    """Step 7; False when the markers are malformed or the file is unreadable or not UTF-8
    (UTF-16 from PowerShell 5.1's ``>``, cp1252): CLAUDE.md is then left as it was."""
    path = repo / "CLAUDE.md"
    raw: bytes | None = None
    try:
        if path.is_file():
            raw = path.read_bytes()
        # Decoding bytes keeps the file's own line endings outside the markers byte-identical.
        text = None if raw is None else raw.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    updated = apply_pointer_block(text)
    if updated is None:
        return False
    if updated != text:
        try:
            path.write_bytes(updated.encode("utf-8"))
        except OSError:
            # Put the old bytes back; if that fails too the OSError reaches init's rollback.
            if raw is None:
                path.unlink(missing_ok=True)
            else:
                path.write_bytes(raw)
            return False
    return True


def init_wiki(
    path: Path,
    branch: str | None = None,
    trailer: str | None = None,
    env: Mapping[str, str] | None = None,
) -> InitResult:
    """Run /roadwiki:init steps 1-8 against the repo holding ``path``."""
    env = os.environ if env is None else env
    toplevel = _git(Path(path), "rev-parse", "--show-toplevel")
    if toplevel.returncode != 0:
        raise InitRefused(f"{Path(path).as_posix()} is not a git repo; nothing changed.")
    repo = Path(toplevel.stdout.strip())
    repo_name = _repo_name(repo)
    wiki = repo / "docs" / "wiki"
    _refuse_non_empty(wiki)
    template = find_template()

    chosen = _choose_branch(repo, branch)
    undo = _Rollback(repo, chosen)
    try:
        _refuse_non_empty(wiki)
        held = _claude_md_held(repo)
        # The template's lint.py finds this same plugin's linter unless the caller names another.
        _install(repo, template, repo_name, {"ROADWIKI_SCRIPTS": str(SCRIPTS_DIR), **os.environ, **env})
        undo.installed = True

        pointer_block: str | None = None
        undo.snapshot_claude_md()
        if not _write_pointer(repo):
            # Malformed markers: CLAUDE.md untouched, the block goes back for pasting by hand.
            held = held or "held: marker problem"
            pointer_block = POINTER_BLOCK

        paths = ["docs/wiki"] if held else ["docs/wiki", "CLAUDE.md"]
        undo.staged = paths
        added = _git(repo, "add", "--", *paths)
        if added.returncode != 0:
            raise InitRefused(f"{_failure_output(added)}\ngit add on {chosen.name} failed; init rolled back.")
        message = ["-m", COMMIT_SUBJECT] + (["-m", trailer] if trailer else [])
        undo.head = _git_out(repo, "rev-parse", "HEAD")
        committed = _git(repo, "commit", *message, "--", *paths)
        if committed.returncode != 0:
            raise InitRefused(f"{_failure_output(committed)}\ngit commit on {chosen.name} failed; init rolled back.")
    except (InitRefused, OSError) as exc:
        raise InitRefused(f"{exc}{undo.run()}") from exc

    return InitResult(
        template_source=template.as_posix(),
        installed_paths=[f"docs/wiki/{p}" for p in _wiki_contents(wiki) if (wiki / p).is_file()],
        branch=chosen.name,
        created_branch=chosen.created,
        commit=_git_out(repo, "rev-parse", "HEAD"),
        claude_md=held or "committed",
        pointer_block=pointer_block,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="wiki_init.py", description="Install and commit a repo-local wiki at docs/wiki/."
    )
    parser.add_argument("repo", nargs="?", default=".", help="the repo (default: current directory)")
    parser.add_argument("--branch", default=None, help="commit on this branch instead of the default choice")
    parser.add_argument("--trailer", default=None, help="second commit-message paragraph (attribution)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result = init_wiki(Path(args.repo), branch=args.branch, trailer=args.trailer)
    except InitRefused as exc:
        print(json.dumps({"error": str(exc)}, indent=2))
        return 1
    print(json.dumps(asdict(result), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
