#!/usr/bin/env python3
r"""Run the frozen checks of a contract.md and print one compact result table.

The /contract harness keeps its testable assertions in a markdown checklist, each with
the exact command that proves it. An evaluator subagent runs this script FIRST so it
pays tokens for the table, not for rediscovering how to run every check. Full command
output never reaches stdout - it goes to the evidence directory.

    python3 "${CLAUDE_PLUGIN_ROOT}/scripts/verify.py"                       # every assertion
    python3 "${CLAUDE_PLUGIN_ROOT}/scripts/verify.py" .harness/contract.md --list
    python3 "${CLAUDE_PLUGIN_ROOT}/scripts/verify.py" --ids A1,A2 --tail 40
    python3 "${CLAUDE_PLUGIN_ROOT}/scripts/verify.py" --section "Part 1" --timeout 120
    python3 "${CLAUDE_PLUGIN_ROOT}/scripts/verify.py" --checked --json       # regression re-run
    python3 "${CLAUDE_PLUGIN_ROOT}/scripts/verify.py" --deadline 900         # whole-run budget
    python3 "${CLAUDE_PLUGIN_ROOT}/scripts/verify.py" --shell /bin/sh        # explicit interpreter

contract.md format - an assertion is a checklist item whose id matches the grammar
[A-Za-z]+\d+[a-z]? (A1, B2a, AC7 - never AC-7, 1., A.7 or 7A), and its check command
sits on an indented line below it:

    ## Part 1 - parser
    - [ ] A1 - An empty input file gives an empty result, not an error
      check: `python -m pytest tests/test_parser.py::test_empty_file -q`
    - [x] A2 - CLI exits non-zero on a malformed config
      check: `python -m app --config tests/bad.toml`
      expect-exit: 2
    - [ ] A3 - Landing page scores >= 7/10 on the design rubric
      rubric: see section Rubric

Continuation keys are check, expect-exit, rubric and note; any other `key: value` line
is warned about and ignored, as is a `check:` that lost its indentation. One check line
is one command: wrap it in a single outer pair of backticks and everything between the
first and the last backtick is the command, so embedded backticks survive. Fenced code
blocks (``` or ~~~, indented or not) are ignored in their entirety.

An empty run must never read as green. An assertion with no `check:` is MANUAL - never
run, never counted as pass or fail, and named in a NOTE under the table. Checklist lines
whose id breaks the grammar are reported as warnings, a contract with no recognized
assertion at all is an error, and a filter that selects nothing is an error unless it
was only --checked/--unchecked (the legitimate first-checkpoint case).

Exit code 0 when nothing failed, 1 when something did - including assertions left unrun
because --deadline ran out - and 2 on a usage or parse error.
This script never edits contract.md - checkoffs are the orchestrator's job.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_TIMEOUT = 600
DEFAULT_DEADLINE = 3600.0
DEFAULT_TAIL = 15
TITLE_WIDTH = 60
CAP_BYTES = 200_000
HEAD_BYTES = 50_000
TAIL_BYTES = 150_000
HARNESS_DIR = ".harness"
GRACE_SECONDS = 2.0
TASKKILL_SECONDS = 10.0  # a taskkill that hangs must not hold the run it is cleaning up after

PASS, FAIL, MANUAL, SKIP = "PASS", "FAIL", "MANUAL", "SKIP"
DEADLINE = "deadline"
KNOWN_KEYS = frozenset({"check", "expect-exit", "rubric", "note"})

HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$")
ASSERTION_RE = re.compile(r"^(\s*)-\s+\[([ xX])\]\s+([A-Za-z]+\d+[a-z]?)\b\s*(.*)$")
CHECKLIST_RE = re.compile(r"^\s*[-*+]\s+\[([ xX])\]\s*(.*)$")
ATTRIBUTE_RE = re.compile(r"^\s*(?:[-*]\s+)?([A-Za-z][A-Za-z-]*)\s*:\s*(.*)$")
UNINDENTED_CHECK_RE = re.compile(r"^check\s*:", re.IGNORECASE)
FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")
SEPARATOR_RE = re.compile(r"^\s*[—–\-:]\s*")
DASHES = str.maketrans({"—": "-", "–": "-", "‒": "-", "―": "-"})


class VerifyError(Exception):
    """A usage or parse problem the caller must fix; the message is meant for the human."""


@dataclass
class Assertion:
    """One checklist item: what is claimed, and the frozen command that proves it."""

    id: str
    title: str
    checked: bool
    section: str
    line: int
    check: str | None = None
    expect_exit: int = 0
    check_line: int = 0


@dataclass
class ParsedContract:
    """Everything one parse of contract.md produced: the assertions and what looked wrong."""

    assertions: list[Assertion] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class Result:
    """The outcome of one assertion, and where its full output landed."""

    assertion: Assertion
    status: str
    exit_code: int | None = None
    timed_out: bool = False
    seconds: float = 0.0
    output: str = ""
    evidence: str | None = None
    skip_reason: str = ""

    @property
    def exit_display(self) -> str:
        if self.status == SKIP:
            return self.skip_reason or "-"
        if self.timed_out:
            return "timeout"
        if self.exit_code is None:
            return "-"
        if self.exit_code != self.assertion.expect_exit:
            return f"{self.exit_code}≠{self.assertion.expect_exit}"
        return str(self.exit_code)

    def exit_cell(self, listing: bool = False) -> str:
        """What the EXIT column shows: never a bare number for something that did not run."""
        if listing or self.status == MANUAL:
            return "-"
        return self.exit_display

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.assertion.id,
            "status": self.status,
            "section": self.assertion.section,
            "title": self.assertion.title,
            "checked": self.assertion.checked,
            "line": self.assertion.line,
            "check": self.assertion.check,
            "expect_exit": self.assertion.expect_exit,
            "exit_code": self.exit_code,
            "exit": self.exit_cell(),
            "skip_reason": self.skip_reason or None,
            "timed_out": self.timed_out,
            "seconds": round(self.seconds, 3),
            "evidence": self.evidence,
        }


# --------------------------------------------------------------------------- parsing

def parse_contract(text: str) -> ParsedContract:
    """Every assertion in document order, plus non-fatal warnings about lines that look
    like assertions or attributes but are not. Raises VerifyError on a duplicate id or a
    second `check:` line, naming the line numbers so the human can fix contract.md."""
    parsed = ParsedContract()
    seen: dict[str, int] = {}
    unrecognized: list[int] = []
    section = ""
    current: Assertion | None = None
    fence: tuple[str, int] | None = None

    for number, raw in enumerate(text.splitlines(), start=1):
        marker = FENCE_RE.match(raw)
        if marker:
            char, width, info = marker.group(1)[0], len(marker.group(1)), marker.group(2)
            if fence is None:
                if char != "`" or "`" not in info:  # ``` with backticks after is not a fence
                    fence = (char, width)
                    continue
            elif char == fence[0] and width >= fence[1] and not info.strip():
                fence = None
                continue
            else:
                continue  # any other marker line inside a fence is just content
        if fence is not None:
            continue

        heading = HEADING_RE.match(raw)
        if heading:
            section, current = heading.group(1).strip(), None
            continue

        item = ASSERTION_RE.match(raw)
        if item:
            _, mark, identifier, rest = item.groups()
            if identifier in seen:
                raise VerifyError(
                    f"duplicate assertion id {identifier!r} at line {number} "
                    f"(already defined at line {seen[identifier]})"
                )
            seen[identifier] = number
            current = Assertion(
                id=identifier,
                title=SEPARATOR_RE.sub("", rest).strip(),
                checked=mark in ("x", "X"),
                section=section,
                line=number,
            )
            parsed.assertions.append(current)
            continue

        if CHECKLIST_RE.match(raw):  # a checkbox whose id breaks the grammar: never silent
            unrecognized.append(number)
            current = None
            continue

        if UNINDENTED_CHECK_RE.match(raw):
            parsed.warnings.append(
                f"WARNING: line {number}: unindented 'check:' is not attached to any assertion"
            )
            current = None
            continue

        if current is None:
            continue
        if not raw.strip():
            continue  # a blank line only ends the block if a non-indented line follows
        if not raw[:1].isspace():
            current = None
            continue
        _apply_attribute(current, raw, number, parsed.warnings)

    if unrecognized:
        lines = ", ".join(str(number) for number in unrecognized)
        parsed.warnings.insert(
            0,
            f"WARNING: {len(unrecognized)} checklist line(s) not recognized as assertions "
            f"(lines {lines}): ids must look like A7",
        )
    return parsed


def _apply_attribute(assertion: Assertion, raw: str, number: int, warnings: list[str]) -> None:
    """Read `check:` / `expect-exit:` off a continuation line; warn about unknown keys."""
    match = ATTRIBUTE_RE.match(raw)
    if not match:
        return
    key, value = match.group(1).lower(), match.group(2).strip()
    if key == "check":
        if assertion.check is not None:
            raise VerifyError(
                f"assertion {assertion.id} has a second 'check:' at line {number} "
                f"(the first is at line {assertion.check_line}); one check per assertion"
            )
        command = unwrap_command(value)
        if not command:
            raise VerifyError(f"assertion {assertion.id} has an empty 'check:' at line {number}")
        assertion.check, assertion.check_line = command, number
    elif key == "expect-exit":
        try:
            assertion.expect_exit = int(value)
        except ValueError as exc:
            raise VerifyError(
                f"assertion {assertion.id} has a non-integer 'expect-exit: {value}' at line {number}"
            ) from exc
    elif key not in KNOWN_KEYS:
        warnings.append(f"WARNING: {assertion.id} line {number}: unknown key '{key}:' ignored")


def unwrap_command(value: str) -> str:
    """One check line is one command. A single outer pair of backticks is the wrapper, so
    everything between the FIRST and the LAST backtick survives - embedded ones included."""
    text = value.strip()
    if len(text) >= 2 and text.startswith("`") and text.endswith("`"):
        return text[1:-1].strip()
    return text


def normalize_section(text: str) -> str:
    """Fold case, collapse whitespace and flatten dash variants so --section is forgiving."""
    return " ".join(text.translate(DASHES).split()).casefold()


def select(
    assertions: list[Assertion],
    ids: str | None = None,
    section: str | None = None,
    checked: bool | None = None,
) -> list[Assertion]:
    """Apply the --ids / --section / --checked filters, which combine with AND."""
    chosen = assertions
    if ids:
        wanted = [part.strip() for part in ids.split(",") if part.strip()]
        known = {a.id for a in assertions}
        unknown = [name for name in wanted if name not in known]
        if unknown:
            raise VerifyError(
                f"unknown assertion id(s): {', '.join(unknown)}; the contract defines "
                + (", ".join(sorted(known)) if known else "none")
            )
        order = {name: index for index, name in enumerate(wanted)}
        chosen = sorted((a for a in chosen if a.id in order), key=lambda a: order[a.id])
    if section:
        needle = normalize_section(section)
        chosen = [a for a in chosen if needle in normalize_section(a.section)]
    if checked is not None:
        chosen = [a for a in chosen if a.checked is checked]
    return chosen


# --------------------------------------------------------------------------- locations

def find_contract(argument: str | None, cwd: Path | None = None) -> Path:
    """The named contract, else contract.md in the CWD, else .harness/contract.md."""
    here = cwd or Path.cwd()
    if argument:
        path = Path(argument).expanduser()
        if not path.is_absolute():
            path = here / path
        if not path.is_file():
            raise VerifyError(f"contract not found: {path}")
        return path
    for candidate in (here / "contract.md", here / HARNESS_DIR / "contract.md"):
        if candidate.is_file():
            return candidate
    raise VerifyError(
        f"no contract.md in {here} or {here / HARNESS_DIR}; pass the path as the first argument"
    )


def default_cwd(contract: Path) -> Path:
    """Nearest ancestor holding a .git, else the contract's folder (.harness -> its parent)."""
    parent = contract.parent
    for folder in (parent, *parent.parents):
        if (folder / ".git").exists():
            return folder
    return parent.parent if parent.name == HARNESS_DIR else parent


def default_out(cwd: Path, now: datetime | None = None) -> Path:
    """A fresh timestamp directory; two runs in the same second never overwrite evidence."""
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    root = cwd / HARNESS_DIR / "eval"
    candidate, suffix = root / stamp, 1
    while candidate.exists():
        suffix += 1
        candidate = root / f"{stamp}-{suffix}"
    return candidate


# --------------------------------------------------------------------------- evidence

def cap(text: str, limit: int = CAP_BYTES, head: int = HEAD_BYTES, tail: int = TAIL_BYTES) -> str:
    """Keep the head and the tail of an oversized log, with a marker for what went. The
    kept bytes never exceed `limit`, so the truncated count can never go negative."""
    data = text.encode("utf-8", errors="replace")
    limit, head, tail = max(limit, 0), max(head, 0), max(tail, 0)
    if len(data) <= limit:
        return text
    span = head + tail
    if span > limit:  # scale the window down proportionally instead of overshooting
        head = limit * head // span
        tail = limit - head
    dropped = len(data) - head - tail
    kept_head = data[:head].decode("utf-8", errors="replace") if head else ""
    kept_tail = data[-tail:].decode("utf-8", errors="replace") if tail else ""
    return kept_head + f"\n[... {dropped} bytes truncated ...]\n" + kept_tail


@dataclass
class Evidence:
    """The run's evidence directory. A read-only sandbox disables it instead of failing."""

    directory: Path | None = None
    error: str = ""
    written: list[str] = field(default_factory=list)

    @classmethod
    def open(cls, directory: Path) -> Evidence:
        try:
            directory.mkdir(parents=True, exist_ok=True)
            (directory / "summary.json").write_text("{}\n", encoding="utf-8")
        except OSError as exc:
            return cls(None, f"{type(exc).__name__}: {exc}")
        return cls(directory)

    @property
    def ok(self) -> bool:
        return self.directory is not None

    def write(self, name: str, text: str) -> str | None:
        """Write one evidence file; a failure disables the directory and is never fatal."""
        if self.directory is None:
            return None
        try:
            (self.directory / name).write_text(cap(text), encoding="utf-8")
        except OSError as exc:
            self.directory, self.error = None, f"{type(exc).__name__}: {exc}"
            return None
        self.written.append(name)
        return name

    def describe(self) -> str:
        return f"evidence: {self.directory}" if self.ok else f"evidence: not written ({self.error})"


def evidence_text(result: Result, cwd: Path) -> str:
    a = result.assertion
    header = [
        f"id: {a.id}",
        f"title: {a.title}",
        f"section: {a.section}",
        f"command: {a.check}",
        f"cwd: {cwd}",
        f"exit: {result.exit_display}  (expected {a.expect_exit})",
        f"duration: {result.seconds:.2f}s",
        f"status: {result.status}",
        "--- combined stdout+stderr ---",
    ]
    return "\n".join(header) + "\n" + result.output


# --------------------------------------------------------------------------- running

def build_command(command: str, shell: str | None) -> tuple[list[str] | str, dict[str, object]]:
    """Either [EXE, '-c', command] or the raw string through the platform default shell."""
    if shell:
        return [shell, "-c", command], {}
    return command, {"shell": True}


def child_env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def kill_tree(process: subprocess.Popen[bytes]) -> None:
    """Best-effort kill of the whole process tree; a shell child must not outlive us."""
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                capture_output=True,
                check=False,
                timeout=TASKKILL_SECONDS,
            )
        except (OSError, subprocess.SubprocessError):  # a hung taskkill still gets the kill below
            pass
    else:
        import signal

        try:
            os.killpg(os.getpgid(process.pid), signal.SIGKILL)
        except (OSError, ProcessLookupError):
            pass
    try:
        process.kill()
    except OSError:
        pass


def _drain(stream, chunks: list[bytes]) -> None:
    """Pump one pipe into `chunks` until EOF. Runs on a daemon thread so a grandchild that
    inherited stdout can never hold the run hostage - we read what we can and move on."""
    try:
        while True:
            block = stream.read1(65536) if hasattr(stream, "read1") else stream.read(65536)
            if not block:
                return
            chunks.append(block)
    except (OSError, ValueError):
        return


def run_check(
    command: str,
    cwd: Path,
    timeout: float,
    shell: str | None = None,
    grace: float = GRACE_SECONDS,
) -> tuple[int | None, str, float, bool]:
    """Run one check. Returns (exit code, combined output, seconds, timed out).

    The process is waited on directly and the pipe is drained by a separate thread, so the
    exit code lands as soon as the direct child exits. If a grandchild still holds stdout,
    the reader gets `grace` seconds, then the tree is killed and we report what arrived."""
    args, extra = build_command(command, shell)
    if os.name != "nt":
        extra["start_new_session"] = True
    started = time.monotonic()
    try:
        process = subprocess.Popen(  # noqa: S602 - the contract's own frozen command
            args,
            cwd=str(cwd),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=child_env(),
            **extra,
        )
    except OSError as exc:
        return None, f"[verify.py could not start the command: {exc}]", time.monotonic() - started, False

    chunks: list[bytes] = []
    reader = threading.Thread(target=_drain, args=(process.stdout, chunks), daemon=True)
    reader.start()

    timed_out = False
    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        kill_tree(process)
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass

    reader.join(grace)
    if reader.is_alive():
        kill_tree(process)  # something the child spawned still owns the pipe
        reader.join(0.2)
    if not reader.is_alive():  # an abandoned reader keeps the handle; never close under it
        try:
            process.stdout.close()
        except OSError:
            pass

    seconds = time.monotonic() - started
    output = b"".join(chunks).decode("utf-8", errors="replace")
    if timed_out:
        output += f"\n[verify.py killed the command after {timeout:g}s]\n"
        return None, output, seconds, True
    return process.returncode, output, seconds, False


def run_all(
    assertions: list[Assertion],
    cwd: Path,
    timeout: float,
    shell: str | None,
    evidence: Evidence,
    execute: bool = True,
    deadline: float | None = None,
) -> list[Result]:
    """Run every assertion that has a check, sequentially, writing evidence as it goes.
    Once the whole-run budget is spent the rest are SKIPPED, which is never green."""
    results: list[Result] = []
    started = time.monotonic()
    for assertion in assertions:
        if assertion.check is None:
            results.append(Result(assertion, MANUAL))
            continue
        if not execute:
            results.append(Result(assertion, SKIP))
            continue
        if deadline is not None and time.monotonic() - started >= deadline:
            results.append(Result(assertion, SKIP, skip_reason=DEADLINE))
            continue
        code, output, seconds, timed_out = run_check(assertion.check, cwd, timeout, shell)
        status = PASS if (not timed_out and code == assertion.expect_exit) else FAIL
        result = Result(assertion, status, code, timed_out, seconds, output)
        result.evidence = evidence.write(f"{assertion.id}.txt", evidence_text(result, cwd))
        results.append(result)
    return results


# --------------------------------------------------------------------------- reporting

def totals(results: list[Result]) -> dict[str, int]:
    counts = {"pass": 0, "fail": 0, "manual": 0, "skipped": 0, "total": len(results)}
    keys = {PASS: "pass", FAIL: "fail", MANUAL: "manual", SKIP: "skipped"}
    for result in results:
        counts[keys[result.status]] += 1
    return counts


def regressions(results: list[Result]) -> list[str]:
    """Failures that were already checked off: the contract went backwards."""
    return [r.assertion.id for r in results if r.status == FAIL and r.assertion.checked]


def deadline_warning(results: list[Result]) -> str | None:
    """The one line that stops a half-finished run from reading as a clean sweep."""
    unrun = [r for r in results if r.status == SKIP and r.skip_reason == DEADLINE]
    if not unrun:
        return None
    return f"WARNING: deadline reached — {len(unrun)} assertion(s) not run"


def manual_note(results: list[Result]) -> str | None:
    """MANUAL assertions ran nothing; say so under the table so nobody counts them green."""
    ids = [r.assertion.id for r in results if r.status == MANUAL]
    if not ids:
        return None
    return (
        f"NOTE: {len(ids)} assertion(s) in scope have no check: "
        f"and must be graded by hand ({', '.join(ids)})"
    )


def shorten(title: str, width: int = TITLE_WIDTH) -> str:
    return title if len(title) <= width else title[: width - 1] + "…"


def table(results: list[Result], listing: bool = False) -> list[str]:
    id_width = max(6, max((len(r.assertion.id) for r in results), default=2) + 2)
    exit_width = max(6, max((len(r.exit_cell(listing)) for r in results), default=4) + 2)
    lines = [
        f"{'ID':<{id_width}}{'STATUS':<8}{'EXIT':<{exit_width}}{'SECS':<6}{'CHECKED':<9}TITLE"
    ]
    for result in results:
        status = "-" if listing else result.status
        secs = "-" if listing or result.status in (MANUAL, SKIP) else f"{result.seconds:.1f}"
        checked = "[x]" if result.assertion.checked else "[ ]"
        lines.append(
            f"{result.assertion.id:<{id_width}}{status:<8}{result.exit_cell(listing):<{exit_width}}"
            f"{secs:<6}{checked:<9}{shorten(result.assertion.title)}"
        )
    return lines


def failure_tails(results: list[Result], tail: int) -> list[str]:
    lines: list[str] = []
    for result in results:
        if result.status != FAIL:
            continue
        lines.append(
            f"--- {result.assertion.id} FAIL: {result.assertion.check} (last {tail} lines)"
        )
        if tail > 0:
            body = [line for line in result.output.splitlines() if line.strip()]
            lines.extend(body[-tail:] or ["(no output)"])
    return lines


def totals_line(results: list[Result]) -> str:
    counts = totals(results)
    line = (
        f"totals: {counts['pass']} pass, {counts['fail']} fail, "
        f"{counts['manual']} manual, {counts['skipped']} skipped"
    )
    regressed = regressions(results)
    return line + (f"  |  regressions: {', '.join(regressed)}" if regressed else "")


def summary(
    results: list[Result],
    contract: Path,
    cwd: Path,
    evidence: Evidence,
    warnings: list[str] | None = None,
) -> dict[str, object]:
    flagged = list(warnings or [])
    late = deadline_warning(results)
    if late:
        flagged.append(late)
    note = manual_note(results)
    return {
        "contract": str(contract),
        "cwd": str(cwd),
        "evidence": str(evidence.directory) if evidence.ok else None,
        "warnings": flagged,
        "notes": [note] if note else [],
        "results": [result.to_dict() for result in results],
        "totals": totals(results),
        "regressions": regressions(results),
    }


def report(
    results: list[Result],
    contract: Path,
    cwd: Path,
    evidence: Evidence,
    tail: int,
    listing: bool,
    warnings: list[str] | None = None,
) -> str:
    lines = [f"contract: {contract}  cwd: {cwd}"]
    if not listing:
        lines.append(evidence.describe())
    lines.extend(warnings or [])
    lines.extend(table(results, listing=listing))
    for line in (manual_note(results), deadline_warning(results)):
        if line:
            lines.append(line)
    if listing:
        lines.extend(
            f"--- {r.assertion.id}: {r.assertion.check or '(manual)'}" for r in results
        )
    else:
        lines.extend(failure_tails(results, tail))
    lines.append(totals_line(results))
    return "\n".join(lines)


# --------------------------------------------------------------------------- CLI

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("contract", nargs="?", help="path to contract.md")
    parser.add_argument("--ids", help="comma-separated assertion ids to run")
    parser.add_argument("--section", help="case-insensitive substring of the section heading")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--checked", action="store_true", help="only assertions already [x]")
    group.add_argument("--unchecked", action="store_true", help="only assertions still [ ]")
    parser.add_argument("--cwd", help="directory the checks run in")
    parser.add_argument("--out", help="evidence directory")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, help="per check, seconds")
    parser.add_argument(
        "--deadline",
        type=float,
        default=DEFAULT_DEADLINE,
        help="whole-run budget in seconds; the rest are SKIPPED and the run exits 1",
    )
    parser.add_argument("--shell", help="run each command as [EXE, '-c', command]")
    parser.add_argument("--tail", type=int, default=DEFAULT_TAIL, help="output lines per failure")
    parser.add_argument("--list", action="store_true", help="parse and print; run nothing")
    parser.add_argument("--json", action="store_true", help="print summary.json instead of the table")
    return parser


def _describe_filters(args: argparse.Namespace) -> str:
    parts = []
    if args.ids:
        parts.append(f"--ids {args.ids}")
    if args.section:
        parts.append(f"--section {args.section!r}")
    return " + ".join(parts)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # a cp1252 console must not crash on the table
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    warnings: list[str] = []
    try:
        contract = find_contract(args.contract)
        parsed = parse_contract(contract.read_text(encoding="utf-8-sig", errors="replace"))
        warnings = parsed.warnings
        if not parsed.assertions:
            raise VerifyError(
                f"no assertions in {contract}; a checklist item must read "
                "'- [ ] A1 - claim' with an id like A7"
            )
        checked = True if args.checked else (False if args.unchecked else None)
        chosen = select(parsed.assertions, args.ids, args.section, checked)
    except OSError as exc:
        print(f"ERROR cannot read the contract: {exc}", file=sys.stderr)
        return 2
    except VerifyError as exc:
        for line in warnings:
            print(line)
        print(f"ERROR {exc}", file=sys.stderr)
        return 2

    if not chosen:
        if not args.json:  # --json carries them in the payload; stdout must stay parseable
            for line in warnings:
                print(line)
        if args.ids or args.section:
            headings = sorted({a.section for a in parsed.assertions if a.section})
            print(
                f"ERROR {_describe_filters(args)} selected no assertions; sections: "
                + (", ".join(headings) if headings else "(none)"),
                file=sys.stderr,
            )
            return 2
        note = "NOTE: no assertions are checked off yet — nothing to re-run"
        if args.json:
            empty = summary([], contract, contract.parent, Evidence(None, "not run"), warnings)
            empty["notes"] = [note]
            print(json.dumps(empty, indent=2))
        else:
            print(note)
        return 0

    cwd = Path(args.cwd).expanduser() if args.cwd else default_cwd(contract)
    if not cwd.is_dir():
        print(f"ERROR --cwd is not a directory: {cwd}", file=sys.stderr)
        return 2

    listing = args.list
    if listing:
        evidence = Evidence(None, "not run (--list)")
    else:
        evidence = Evidence.open(Path(args.out).expanduser() if args.out else default_out(cwd))

    results = run_all(
        chosen,
        cwd,
        args.timeout,
        args.shell,
        evidence,
        execute=not listing,
        deadline=None if listing else args.deadline,
    )
    payload = summary(results, contract, cwd, evidence, warnings)
    if not listing and evidence.ok:
        evidence.write("summary.json", json.dumps(payload, indent=2) + "\n")
        payload["evidence"] = str(evidence.directory) if evidence.ok else None

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(report(results, contract, cwd, evidence, max(0, args.tail), listing, warnings))
    if totals(results)["fail"] or deadline_warning(results):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
