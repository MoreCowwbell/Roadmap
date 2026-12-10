"""Tests for the /contract verify runner.

Run from the repo root:  python -m unittest plugins/contract/tests/test_verify.py
"""
from __future__ import annotations

import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "verify.py"
_spec = importlib.util.spec_from_file_location("contract_verify", SCRIPT)
verify = importlib.util.module_from_spec(_spec)
sys.modules["contract_verify"] = verify
_spec.loader.exec_module(verify)

PY = f'"{sys.executable}"'


def py(code: str) -> str:
    """A check command that works through both cmd.exe and sh: only single quotes inside."""
    return f'{PY} -c "{code}"'


def pid_alive(pid: int) -> bool | None:
    """True/False, or None when this platform will not tell us cheaply."""
    if os.name == "nt":
        try:
            done = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if done.returncode != 0:
            return None
        return str(pid) in done.stdout
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return None
    return True


OK = py("import sys; sys.exit(0)")
BOOM = py("import sys; print('boom'); sys.exit(3)")
SPLAT = py("import sys; print('splat'); sys.exit(3)")
SLEEP = py("import time; time.sleep(5)")

CONTRACT = f"""# Contract

## Part 1 - parser

- [ ] A1 - An empty input file gives an empty result and the run continues
  check: `{OK}`
- [x] A2 - CLI exits non-zero on a malformed config
  check: `{BOOM}`
  expect-exit: 3

## Part 2 - surface

- [x] B1 - The status endpoint answers
  check: {SPLAT}
- [ ] B2a - Landing page scores >= 7/10 on the design rubric
  rubric: see the Rubric section
"""


class ParseTests(unittest.TestCase):
    def parse(self, text: str) -> list:
        return verify.parse_contract(text).assertions

    def warnings(self, text: str) -> list[str]:
        return verify.parse_contract(text).warnings

    def test_parses_ids_titles_state_section_and_checks(self):
        found = self.parse(CONTRACT)
        self.assertEqual([a.id for a in found], ["A1", "A2", "B1", "B2a"])
        a1, a2, b1, b2 = found
        self.assertEqual(
            a1.title,
            "An empty input file gives an empty result and the run continues",
        )
        self.assertEqual((a1.checked, a2.checked, b1.checked, b2.checked), (False, True, True, False))
        self.assertEqual((a1.section, b1.section), ("Part 1 - parser", "Part 2 - surface"))
        self.assertEqual(a1.check, OK)
        self.assertEqual((a1.expect_exit, a2.expect_exit), (0, 3))
        self.assertEqual(b1.check, SPLAT)  # no backticks: the rest of the line
        self.assertIsNone(b2.check)  # rubric only -> MANUAL
        self.assertEqual(a1.line, 5)
        self.assertEqual(self.warnings(CONTRACT), [])

    def test_separator_stripping_and_em_dash(self):
        found = self.parse("- [ ] A1 — em dash title\n- [x] A2: colon title\n- [ ] A3 bare title\n")
        self.assertEqual([a.title for a in found], ["em dash title", "colon title", "bare title"])

    def test_blank_line_then_unindented_ends_the_block(self):
        text = (
            "- [ ] A1 - kept\n"
            "  check: `one`\n"
            "\n"
            "  expect-exit: 4\n"
            "\n"
            "Prose paragraph.\n"
            "  check: `stray`\n"
            "## Later\n"
            "- [ ] A2 - after heading\n"
        )
        found = self.parse(text)
        self.assertEqual((found[0].check, found[0].expect_exit), ("one", 4))
        self.assertEqual(found[1].section, "Later")
        self.assertIsNone(found[1].check)

    def test_duplicate_id_is_a_parse_error_naming_both_lines(self):
        with self.assertRaises(verify.VerifyError) as ctx:
            self.parse("- [ ] A1 - one\n- [ ] A1 - two\n")
        self.assertIn("line 2", str(ctx.exception))
        self.assertIn("line 1", str(ctx.exception))

    def test_second_check_is_a_parse_error(self):
        with self.assertRaises(verify.VerifyError) as ctx:
            self.parse("- [ ] A1 - one\n  check: `a`\n  check: `b`\n")
        self.assertIn("line 3", str(ctx.exception))
        with self.assertRaises(verify.VerifyError):
            self.parse("- [ ] A1 - one\n  check:\n")
        with self.assertRaises(verify.VerifyError):
            self.parse("- [ ] A1 - one\n  check: `a`\n  expect-exit: two\n")

    # ---------------------------------------------------- unrecognized checklist lines
    def test_checklist_lines_that_are_not_assertions_are_warned_about(self):
        text = (
            "## Part\n"
            "- [ ] A1 - good\n"
            "- [ ] AC-7 - dashed id\n"
            "- [x] 1. numbered id\n"
            "- [ ] A.7 dotted id\n"
            "* [ ] 7A digits first\n"
        )
        parsed = verify.parse_contract(text)
        self.assertEqual([a.id for a in parsed.assertions], ["A1"])
        self.assertEqual(
            parsed.warnings,
            [
                "WARNING: 4 checklist line(s) not recognized as assertions "
                "(lines 3, 4, 5, 6): ids must look like A7"
            ],
        )

    def test_unrecognized_item_does_not_adopt_the_previous_checks_block(self):
        parsed = verify.parse_contract(
            "- [ ] A1 - good\n  check: `mine`\n- [ ] 9 - bad\n  check: `theirs`\n"
        )
        self.assertEqual(parsed.assertions[0].check, "mine")
        self.assertEqual(len(parsed.assertions), 1)

    # ----------------------------------------------------------- unknown attribute keys
    def test_unknown_attribute_key_is_a_non_fatal_warning(self):
        parsed = verify.parse_contract(
            "- [ ] A4 - one\n  check: `a`\n  note: fine\n  rubric: fine\n  checks: typo\n"
        )
        self.assertEqual(parsed.assertions[0].check, "a")
        self.assertEqual(
            parsed.warnings, ["WARNING: A4 line 5: unknown key 'checks:' ignored"]
        )

    def test_unindented_check_is_flagged_as_detached(self):
        parsed = verify.parse_contract("- [ ] A1 - one\n  check: `a`\ncheck: `lost`\n")
        self.assertEqual(parsed.assertions[0].check, "a")
        self.assertEqual(
            parsed.warnings,
            ["WARNING: line 3: unindented 'check:' is not attached to any assertion"],
        )

    # ---------------------------------------------------------------------- code fences
    def test_fenced_blocks_are_ignored_entirely(self):
        text = (
            "## Part 1\n"
            "- [ ] A1 - real\n"
            "  check: `one`\n"
            "```\n"
            "## Fake heading\n"
            "- [ ] A2 - fenced away\n"
            "  check: `nope`\n"
            "- [ ] bad id in a fence\n"
            "check: `detached in a fence`\n"
            "```\n"
            "- [ ] A3 - after the fence\n"
        )
        parsed = verify.parse_contract(text)
        self.assertEqual([a.id for a in parsed.assertions], ["A1", "A3"])
        self.assertEqual(parsed.assertions[1].section, "Part 1")
        self.assertEqual(parsed.warnings, [])

    def test_indented_and_tilde_fences(self):
        parsed = verify.parse_contract(
            "- [ ] A1 - x\n"
            "  ```python\n"
            "  check: `inside`\n"
            "  ```\n"
            "  ~~~\n"
            "  check: `also inside`\n"
            "  ~~~\n"
            "  check: `outside`\n"
        )
        self.assertEqual(parsed.assertions[0].check, "outside")

    # ------------------------------------------------------------------------ backticks
    def test_command_is_everything_between_the_first_and_last_backtick(self):
        parsed = verify.parse_contract(
            "- [ ] A1 - a\n  check: `echo a` and `echo b`\n"
            "- [ ] A2 - b\n  check: `grep -q '`' f`\n"
            "- [ ] A3 - c\n  check: python -m pytest -q\n"
        )
        self.assertEqual(
            [a.check for a in parsed.assertions],
            ["echo a` and `echo b", "grep -q '`' f", "python -m pytest -q"],
        )


class FilterTests(unittest.TestCase):
    def setUp(self):
        self.assertions = verify.parse_contract(CONTRACT).assertions

    def test_filters_combine_with_and(self):
        ids = lambda **kw: [a.id for a in verify.select(self.assertions, **kw)]  # noqa: E731
        self.assertEqual(ids(), ["A1", "A2", "B1", "B2a"])
        self.assertEqual(ids(ids="B1,A1"), ["B1", "A1"])
        self.assertEqual(ids(section="part 1"), ["A1", "A2"])
        self.assertEqual(ids(checked=True), ["A2", "B1"])
        self.assertEqual(ids(checked=False), ["A1", "B2a"])
        self.assertEqual(ids(section="PART 2", checked=True), ["B1"])

    def test_unknown_id_is_an_error(self):
        with self.assertRaises(verify.VerifyError) as ctx:
            verify.select(self.assertions, ids="A1,Z9")
        self.assertIn("Z9", str(ctx.exception))

    # ---------------------------------------------------------- tolerant --section match
    def test_section_matching_normalizes_dashes_and_whitespace(self):
        ids = lambda text: [a.id for a in verify.select(self.assertions, section=text)]  # noqa: E731
        for spelling in ("Part 1 - parser", "part 1 — parser", "PART   1 – PARSER", " part 1 ‒ parser "):
            self.assertEqual(ids(spelling), ["A1", "A2"], spelling)
        self.assertEqual(verify.normalize_section("  A —  B\tC "), "a - b c")


class HelperTests(unittest.TestCase):
    def test_cap_keeps_head_and_tail_with_a_marker(self):
        text = "H" * 100 + "M" * 400 + "T" * 100
        capped = verify.cap(text, limit=200, head=50, tail=150)
        self.assertLess(len(capped.encode("utf-8")), 260)
        self.assertTrue(capped.startswith("H" * 50))
        self.assertTrue(capped.endswith("T" * 100))
        self.assertIn("[... 400 bytes truncated ...]", capped)
        self.assertEqual(verify.cap("short", limit=200, head=50, tail=150), "short")

    # ------------------------------------------------------------------------------ cap
    def test_cap_clamps_when_the_window_is_wider_than_the_limit(self):
        text = "H" * 100 + "M" * 400 + "T" * 100
        capped = verify.cap(text, limit=100, head=50, tail=150)
        marker = "\n[... 500 bytes truncated ...]\n"
        self.assertIn(marker, capped)
        kept = len(capped.encode("utf-8")) - len(marker.encode("utf-8"))
        self.assertEqual(kept, 100)  # head 25 + tail 75, never more than the limit
        self.assertTrue(capped.startswith("H" * 25))
        self.assertTrue(capped.endswith("T" * 75))

    def test_cap_never_reports_a_negative_truncation(self):
        for limit in (0, 1, 7, 40):
            capped = verify.cap("x" * 600, limit=limit, head=50, tail=150)
            self.assertNotIn("-", capped.split("[... ")[1].split(" bytes")[0])

    def test_build_command_honours_shell(self):
        self.assertEqual(verify.build_command("ls", "/bin/sh"), (["/bin/sh", "-c", "ls"], {}))
        self.assertEqual(verify.build_command("ls", None), ("ls", {"shell": True}))

    def test_shorten_title(self):
        self.assertEqual(verify.shorten("abc", 60), "abc")
        long = "x" * 80
        self.assertEqual(len(verify.shorten(long)), 60)
        self.assertTrue(verify.shorten(long).endswith("…"))

    def test_child_env_pins_encoding_and_bytecode(self):
        env = verify.child_env()
        self.assertEqual(env["PYTHONIOENCODING"], "utf-8")
        self.assertEqual(env["PYTHONDONTWRITEBYTECODE"], "1")

    # ------------------------------------------------------------ evidence dir collision
    def test_default_out_never_reuses_an_existing_timestamp_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            now = datetime(2026, 9, 19, 12, 0, 0, tzinfo=timezone.utc)
            first = verify.default_out(root, now)
            self.assertTrue(first.name.endswith("Z"))
            first.mkdir(parents=True)
            second = verify.default_out(root, now)
            self.assertEqual(second.name, f"{first.name}-2")
            second.mkdir()
            self.assertEqual(verify.default_out(root, now).name, f"{first.name}-3")


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.contract = self.root / "contract.md"
        self.contract.write_text(CONTRACT, encoding="utf-8")
        self.out = self.root / "evidence"

    def tearDown(self):
        self.tmp.cleanup()

    def run_main(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = verify.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def base(self, *extra: str) -> list[str]:
        return [str(self.contract), "--cwd", str(self.root), "--out", str(self.out), *extra]

    # ------------------------------------------------------------------ running
    def test_pass_fail_and_expected_exit(self):
        code, out, _ = self.run_main(*self.base())
        self.assertEqual(code, 1)
        self.assertIn(f"contract: {self.contract}", out)
        self.assertIn(f"evidence: {self.out}", out)
        self.assertRegex(out, r"A1\s+PASS\s+0\s")
        self.assertRegex(out, r"A2\s+PASS\s+3\s")  # exit 3 matches expect-exit: 3
        self.assertRegex(out, r"B1\s+FAIL\s+3≠0\s")  # exit 3, nothing expected but 0
        self.assertRegex(out, r"B2a\s+MANUAL\s+-\s+-\s")
        self.assertIn("totals: 2 pass, 1 fail, 1 manual, 0 skipped", out)
        self.assertIn("regressions: B1", out)

    def test_tail_only_for_failures(self):
        _, out, _ = self.run_main(*self.base())
        self.assertIn(f"--- B1 FAIL: {SPLAT} (last 15 lines)", out)
        self.assertEqual(out.count("splat"), 2)  # once in the command, once in the tail
        self.assertNotIn("boom", out)  # A2 passed: its output is never printed
        self.assertNotIn("--- A2 FAIL", out)

        _, out, _ = self.run_main(*self.base("--ids", "B1", "--tail", "0"))
        self.assertEqual(out.count("splat"), 1)  # the command line only, no tail body

    def test_exit_zero_when_nothing_fails(self):
        code, out, _ = self.run_main(*self.base("--ids", "A1,A2,B2a"))
        self.assertEqual(code, 0)
        self.assertIn("totals: 2 pass, 0 fail, 1 manual, 0 skipped", out)
        self.assertNotIn("regressions", out)

    def test_timeout_fails_and_is_labelled(self):
        contract = self.root / "slow.md"
        contract.write_text(f"## Slow\n- [ ] S1 - sleeps\n  check: `{SLEEP}`\n", encoding="utf-8")
        code, out, _ = self.run_main(
            str(contract), "--cwd", str(self.root), "--out", str(self.out), "--timeout", "1"
        )
        self.assertEqual(code, 1)
        self.assertRegex(out, r"S1\s+FAIL\s+timeout\s")
        self.assertIn("totals: 0 pass, 1 fail", out)
        self.assertIn("killed the command after 1s", (self.out / "S1.txt").read_text(encoding="utf-8"))

    def test_filters_reach_the_cli(self):
        code, out, _ = self.run_main(*self.base("--section", "part 1"))
        self.assertEqual(code, 0)
        self.assertIn("A1", out)
        self.assertNotIn("B1", out)

        code, out, _ = self.run_main(*self.base("--checked"))
        self.assertEqual(code, 1)
        self.assertIn("totals: 1 pass, 1 fail, 0 manual, 0 skipped", out)

        code, out, _ = self.run_main(*self.base("--unchecked"))
        self.assertEqual(code, 0)
        self.assertIn("totals: 1 pass, 0 fail, 1 manual, 0 skipped", out)

    # ----------------------------------------------------------------- evidence
    def test_evidence_files_and_summary_json(self):
        self.run_main(*self.base())
        self.assertEqual(
            sorted(p.name for p in self.out.iterdir()),
            ["A1.txt", "A2.txt", "B1.txt", "summary.json"],
        )
        a2 = (self.out / "A2.txt").read_text(encoding="utf-8")
        self.assertIn(f"command: {BOOM}", a2)
        self.assertIn(f"cwd: {self.root}", a2)
        self.assertIn("exit: 3  (expected 3)", a2)
        self.assertIn("status: PASS", a2)
        self.assertIn("boom", a2)

        data = json.loads((self.out / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(data["contract"], str(self.contract))
        self.assertEqual(data["totals"], {"pass": 2, "fail": 1, "manual": 1, "skipped": 0, "total": 4})
        self.assertEqual(data["regressions"], ["B1"])
        by_id = {r["id"]: r for r in data["results"]}
        self.assertEqual(by_id["A2"]["evidence"], "A2.txt")
        self.assertEqual(by_id["B2a"]["status"], "MANUAL")
        self.assertIsNone(by_id["B2a"]["check"])

    def test_unwritable_out_falls_back_without_failing(self):
        blocker = self.root / "blocker.txt"
        blocker.write_text("not a directory", encoding="utf-8")
        code, out, err = self.run_main(
            str(self.contract), "--cwd", str(self.root), "--out", str(blocker / "eval"), "--ids", "A1"
        )
        self.assertEqual((code, err), (0, ""))
        self.assertIn("evidence: not written (", out)
        self.assertRegex(out, r"A1\s+PASS")

    def test_default_out_lands_under_the_harness_dir(self):
        code, out, _ = self.run_main(str(self.contract), "--cwd", str(self.root), "--ids", "A1")
        self.assertEqual(code, 0)
        runs = sorted((self.root / ".harness" / "eval").iterdir())
        self.assertEqual(len(runs), 1)
        self.assertIn(f"evidence: {runs[0]}", out)
        self.assertTrue((runs[0] / "A1.txt").exists())

    # --------------------------------------------------------- listing and json
    def test_list_runs_nothing(self):
        marker = self.root / "ran.txt"
        contract = self.root / "side_effect.md"
        command = py(f"import pathlib; pathlib.Path(r'{marker}').write_text('ran')")
        contract.write_text(f"## Effects\n- [ ] E1 - writes a file\n  check: `{command}`\n", encoding="utf-8")
        code, out, _ = self.run_main(str(contract), "--cwd", str(self.root), "--list")
        self.assertEqual(code, 0)
        self.assertFalse(marker.exists())
        self.assertFalse((self.root / ".harness").exists())
        self.assertRegex(out, r"E1\s+-\s+-\s+-\s")
        self.assertIn(f"--- E1: {command}", out)
        self.assertIn("totals: 0 pass, 0 fail, 0 manual, 1 skipped", out)

    def test_json_output_parses_and_replaces_the_table(self):
        code, out, _ = self.run_main(*self.base("--ids", "A1,B1", "--json"))
        self.assertEqual(code, 1)
        data = json.loads(out)
        self.assertEqual([r["id"] for r in data["results"]], ["A1", "B1"])
        self.assertEqual([r["status"] for r in data["results"]], ["PASS", "FAIL"])
        self.assertEqual(data["results"][1]["exit"], "3≠0")
        self.assertEqual(data["evidence"], str(self.out))
        self.assertNotIn("STATUS", out)

    # ------------------------------------------------------------ --json with --list
    def test_json_together_with_list_parses_and_runs_nothing(self):
        marker = self.root / "ran.txt"
        contract = self.root / "both.md"
        command = py(f"import pathlib; pathlib.Path(r'{marker}').write_text('ran')")
        contract.write_text(
            f"## Effects\n- [ ] E1 - writes a file\n  check: `{command}`\n"
            "- [ ] E2 - graded by hand\n  rubric: see below\n",
            encoding="utf-8",
        )
        code, out, err = self.run_main(str(contract), "--cwd", str(self.root), "--list", "--json")
        self.assertEqual((code, err), (0, ""))
        self.assertFalse(marker.exists())
        data = json.loads(out)
        self.assertIsNone(data["evidence"])
        self.assertEqual([r["status"] for r in data["results"]], ["SKIP", "MANUAL"])
        self.assertIsNone(data["results"][0]["skip_reason"])
        self.assertEqual(data["totals"]["skipped"], 1)
        self.assertEqual(data["notes"], ["NOTE: 1 assertion(s) in scope have no check: "
                                         "and must be graded by hand (E2)"])

    # -------------------------------------------------------------- exit code 2
    def test_usage_and_parse_errors_exit_two(self):
        code, _, err = self.run_main(str(self.root / "nope.md"))
        self.assertEqual(code, 2)
        self.assertIn("contract not found", err)

        code, _, err = self.run_main(*self.base("--ids", "Z9"))
        self.assertEqual(code, 2)
        self.assertIn("unknown assertion id", err)

        bad = self.root / "dupe.md"
        bad.write_text("- [ ] A1 - one\n- [ ] A1 - two\n", encoding="utf-8")
        code, _, err = self.run_main(str(bad), "--cwd", str(self.root), "--list")
        self.assertEqual(code, 2)
        self.assertIn("duplicate assertion id", err)

        code, _, err = self.run_main(*self.base("--cwd", str(self.root / "missing")))
        self.assertEqual(code, 2)
        self.assertIn("--cwd is not a directory", err)

    # ------------------------------------- an empty run must never read as green (1, 2)
    def test_contract_with_no_recognized_assertion_exits_two(self):
        bad = self.root / "none.md"
        bad.write_text(
            "# Contract\n\n## Part 1\n\n- [ ] AC-7 - dashed id\n- [x] 1. numbered\n",
            encoding="utf-8",
        )
        code, out, err = self.run_main(str(bad), "--cwd", str(self.root), "--out", str(self.out))
        self.assertEqual(code, 2)
        self.assertIn(
            "WARNING: 2 checklist line(s) not recognized as assertions (lines 5, 6): "
            "ids must look like A7",
            out,
        )
        self.assertIn("no assertions in", err)
        self.assertNotIn("totals:", out)

    def test_warning_precedes_the_table_and_reaches_the_json(self):
        mixed = self.root / "mixed.md"
        mixed.write_text(
            f"## Part 1\n- [ ] A1 - good\n  check: `{OK}`\n- [ ] AC-7 - dashed id\n",
            encoding="utf-8",
        )
        code, out, _ = self.run_main(str(mixed), "--cwd", str(self.root), "--out", str(self.out))
        self.assertEqual(code, 0)
        warning = (
            "WARNING: 1 checklist line(s) not recognized as assertions (lines 4): "
            "ids must look like A7"
        )
        self.assertIn(warning, out)
        self.assertLess(out.index(warning), out.index("STATUS"))

        code, out, _ = self.run_main(
            str(mixed), "--cwd", str(self.root), "--out", str(self.out / "two"), "--json"
        )
        self.assertEqual(json.loads(out)["warnings"], [warning])

    def test_empty_ids_or_section_selection_exits_two(self):
        code, _, err = self.run_main(*self.base("--section", "part 9"))
        self.assertEqual(code, 2)
        self.assertIn("--section 'part 9' selected no assertions", err)
        self.assertIn("Part 1 - parser, Part 2 - surface", err)

        code, _, err = self.run_main(*self.base("--ids", "A1", "--section", "part 2"))
        self.assertEqual(code, 2)
        self.assertIn("--ids A1 + --section 'part 2' selected no assertions", err)
        self.assertFalse(self.out.exists())

    def test_checked_selecting_nothing_is_the_first_checkpoint_case(self):
        fresh = self.root / "fresh.md"
        fresh.write_text(f"## Part 1\n- [ ] A1 - new\n  check: `{OK}`\n", encoding="utf-8")
        code, out, err = self.run_main(
            str(fresh), "--cwd", str(self.root), "--out", str(self.out), "--checked"
        )
        self.assertEqual((code, err), (0, ""))
        self.assertIn("NOTE: no assertions are checked off yet — nothing to re-run", out)
        self.assertNotIn("totals:", out)
        self.assertFalse(self.out.exists())

        done = self.root / "done.md"
        done.write_text(f"## Part 1\n- [x] A1 - old\n  check: `{OK}`\n", encoding="utf-8")
        code, out, err = self.run_main(
            str(done), "--cwd", str(self.root), "--out", str(self.out), "--unchecked"
        )
        self.assertEqual((code, err), (0, ""))
        self.assertIn("NOTE: no assertions are checked off yet", out)

    # ------------------------------------------------------------- MANUAL visibility
    def test_manual_assertions_are_named_under_the_table(self):
        manual = self.root / "manual.md"
        manual.write_text(
            f"## Part 1\n- [ ] A3 - by hand\n  rubric: r\n"
            f"- [ ] A7 - runs\n  check: `{OK}`\n- [ ] A9 - by hand too\n",
            encoding="utf-8",
        )
        code, out, _ = self.run_main(
            str(manual), "--cwd", str(self.root), "--out", str(self.out)
        )
        self.assertEqual(code, 0)
        note = "NOTE: 2 assertion(s) in scope have no check: and must be graded by hand (A3, A9)"
        self.assertIn(note, out)
        self.assertGreater(out.index(note), out.index("STATUS"))

    # ----------------------------------------------------------------- BOM and CRLF
    def test_byte_order_mark_and_crlf_line_endings(self):
        raw = self.root / "bom.md"
        raw.write_bytes(
            "﻿## Part 1\r\n- [ ] A1 - first\r\n  check: `{cmd}`\r\n"
            "- [x] A2 - second\r\n  check: `{cmd}`\r\n  expect-exit: 0\r\n".format(cmd=OK).encode("utf-8")
        )
        code, out, err = self.run_main(
            str(raw), "--cwd", str(self.root), "--out", str(self.out)
        )
        self.assertEqual((code, err), (0, ""))
        self.assertRegex(out, r"A1\s+PASS\s+0\s")
        self.assertRegex(out, r"A2\s+PASS\s+0\s")
        self.assertIn("totals: 2 pass, 0 fail, 0 manual, 0 skipped", out)
        self.assertNotIn("﻿", out)

    # ---------------------------------------------------------------------- deadline
    def test_deadline_skips_the_rest_and_the_run_is_not_green(self):
        slow = self.root / "budget.md"
        slow.write_text(
            f"## Part 1\n- [ ] D1 - slow\n  check: `{py('import time; time.sleep(1.5)')}`\n"
            f"- [ ] D2 - never runs\n  check: `{OK}`\n"
            f"- [ ] D3 - never runs either\n  check: `{OK}`\n",
            encoding="utf-8",
        )
        code, out, _ = self.run_main(
            str(slow), "--cwd", str(self.root), "--out", str(self.out), "--deadline", "1"
        )
        self.assertEqual(code, 1)
        self.assertRegex(out, r"D1\s+PASS\s+0\s")
        self.assertRegex(out, r"D2\s+SKIP\s+deadline\s")
        self.assertRegex(out, r"D3\s+SKIP\s+deadline\s")
        self.assertIn("WARNING: deadline reached — 2 assertion(s) not run", out)
        self.assertIn("totals: 1 pass, 0 fail, 0 manual, 2 skipped", out)
        self.assertFalse((self.out / "D2.txt").exists())

        data = json.loads((self.out / "summary.json").read_text(encoding="utf-8"))
        by_id = {r["id"]: r for r in data["results"]}
        self.assertEqual(by_id["D2"]["exit"], "deadline")
        self.assertEqual(by_id["D2"]["skip_reason"], "deadline")
        self.assertIn("WARNING: deadline reached — 2 assertion(s) not run", data["warnings"])

    def test_exhausted_deadline_runs_nothing_and_still_exits_one(self):
        code, out, _ = self.run_main(*self.base("--deadline", "0"))
        self.assertEqual(code, 1)
        self.assertIn("totals: 0 pass, 0 fail, 1 manual, 3 skipped", out)
        self.assertIn("WARNING: deadline reached — 3 assertion(s) not run", out)

    # ------------------------------------------------------------------------- --shell
    def test_shell_flag_runs_the_command_through_the_named_interpreter(self):
        contract = self.root / "shell.md"
        contract.write_text(
            "## Part 1\n"
            "- [ ] S1 - snippet exits clean\n  check: `import sys; sys.exit(0)`\n"
            "- [ ] S2 - snippet exits 5\n  check: `import sys; print('via shell'); sys.exit(5)`\n"
            "  expect-exit: 5\n",
            encoding="utf-8",
        )
        code, out, err = self.run_main(
            str(contract), "--cwd", str(self.root), "--out", str(self.out),
            "--shell", sys.executable,
        )
        self.assertEqual((code, err), (0, ""))
        self.assertRegex(out, r"S1\s+PASS\s+0\s")
        self.assertRegex(out, r"S2\s+PASS\s+5\s")
        self.assertIn("via shell", (self.out / "S2.txt").read_text(encoding="utf-8"))


class ProcessTreeTests(unittest.TestCase):
    """The runner must not be held hostage by whatever a check leaves behind."""

    def setUp(self):
        # a detached grandchild can outlive the test and pin the directory on Windows
        self.tmp = tempfile.mkdtemp()  # ignore_cleanup_errors needs Python 3.10
        self.root = Path(self.tmp)
        self.out = self.root / "evidence"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_main(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = verify.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    # ------------------------------------------------- a grandchild holding stdout
    def test_detached_grandchild_on_stdout_does_not_stall_the_run(self):
        holder = self.root / "holder.py"
        holder.write_text(
            "import os, subprocess, sys, tempfile\n"
            "kw = {'creationflags': 0x00000008} if os.name == 'nt' else {'start_new_session': True}\n"
            "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'],\n"
            "                 cwd=tempfile.gettempdir(),\n"
            "                 stdout=sys.stdout, stderr=subprocess.STDOUT, **kw)\n"
            "print('parent done', flush=True)\n"
            "sys.exit(7)\n",
            encoding="utf-8",
        )
        contract = self.root / "hold.md"
        contract.write_text(
            f'## Part 1\n- [ ] G1 - exits while a grandchild keeps stdout open\n'
            f'  check: `{PY} "{holder}"`\n  expect-exit: 7\n',
            encoding="utf-8",
        )
        started = time.monotonic()
        code, out, err = self.run_main(
            str(contract), "--cwd", str(self.root), "--out", str(self.out), "--timeout", "20"
        )
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 15.0, f"the run waited {elapsed:.1f}s for a pipe it should abandon")
        self.assertEqual((code, err), (0, ""))
        self.assertRegex(out, r"G1\s+PASS\s+7\s")  # the DIRECT child's exit code
        self.assertIn("parent done", (self.out / "G1.txt").read_text(encoding="utf-8"))

    # ------------------------------------------------ the timeout path reaps the tree
    def test_timeout_kills_the_grandchild_too(self):
        pidfile = self.root / "grandchild.pid"
        reaper = self.root / "reaper.py"
        reaper.write_text(
            "import pathlib, subprocess, sys, tempfile, time\n"
            "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'],\n"
            "                         cwd=tempfile.gettempdir())\n"
            "pathlib.Path(sys.argv[1]).write_text(str(child.pid), encoding='utf-8')\n"
            "time.sleep(120)\n",
            encoding="utf-8",
        )
        contract = self.root / "reap.md"
        contract.write_text(
            f'## Part 1\n- [ ] R1 - leaves a grandchild behind\n'
            f'  check: `{PY} "{reaper}" "{pidfile}"`\n',
            encoding="utf-8",
        )
        code, out, _ = self.run_main(
            str(contract), "--cwd", str(self.root), "--out", str(self.out), "--timeout", "3"
        )
        self.assertEqual(code, 1)
        self.assertRegex(out, r"R1\s+FAIL\s+timeout\s")
        self.assertTrue(pidfile.exists(), "the check never reported its grandchild's pid")
        pid = int(pidfile.read_text(encoding="utf-8").strip())

        if pid_alive(pid) is None:
            self.skipTest("this platform will not report pid liveness")
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            alive = pid_alive(pid)
            if alive is None:
                self.skipTest("this platform will not report pid liveness")
            if not alive:
                return
            time.sleep(0.25)
        self.fail(f"grandchild pid {pid} survived the timeout kill")

    # ------------------------------------------------ a hung taskkill is bounded
    @unittest.skipUnless(os.name == "nt", "taskkill runs on Windows only")
    def test_hung_taskkill_is_bounded_and_the_kill_still_runs(self):
        calls: list[dict] = []

        def hung(args, **kwargs):
            calls.append(kwargs)
            raise subprocess.TimeoutExpired(args, kwargs.get("timeout") or 0)

        class Child:
            pid, killed = 4242, False

            def kill(self):
                self.killed = True

        child = Child()
        real = verify.subprocess.run
        verify.subprocess.run = hung
        try:
            verify.kill_tree(child)  # must not raise
        finally:
            verify.subprocess.run = real
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].get("timeout"), verify.TASKKILL_SECONDS, "taskkill is given a bound")
        self.assertTrue(child.killed, "the direct kill still runs after a hung taskkill")


if __name__ == "__main__":
    unittest.main()
