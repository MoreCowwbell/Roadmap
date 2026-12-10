"""Tests for the run-speed step: the Codex guard (one attempt per slice).

Helpers come from test_roadmap_state; the fake companion counts the jobs it starts."""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))  # the tests folder is not on the path by itself

import roadmap_state as rs  # noqa: E402
from test_roadmap_state import (  # noqa: E402
    FAKE_COMPANION, HANDOFF, REPORTS, _codex_slice, _fake_codex, _relaunch, _row, make_repo, make_state, needs_git,
    run_cli, watched_slice,
)

JOB = "task-fake01-abc123"


class Fake:
    """One slice's Codex setup: the state, the fake companion and its job counter."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str = "completed") -> None:
        self.tmp = tmp_path
        self.state = _codex_slice(tmp_path)
        self.home = Path(self.state.header["home"])
        _fake_codex(monkeypatch, mode)
        self.started = tmp_path / "started.log"
        monkeypatch.setenv("FAKE_CODEX_STARTED", str(self.started))
        self.cancels = tmp_path / "cancel.log"
        monkeypatch.setenv("FAKE_CODEX_CANCEL_LOG", str(self.cancels))
        self.monkeypatch = monkeypatch

    def mode(self, mode: str) -> None:
        self.monkeypatch.setenv("FAKE_CODEX_MODE", mode)

    def jobs(self) -> int:
        return len(self.started.read_text(encoding="utf-8").split()) if self.started.is_file() else 0

    def run(self, name: str = "codex-ui.md", **kwargs: Any) -> dict[str, Any]:
        return rs.codex_run(self.state, self.tmp, "ui", self.tmp / "scratch" / name, **kwargs)

    def record(self) -> dict[str, Any]:
        return rs.codex_record_read(self.home, self.state.slug, "ui")

    def write_record(self, **fields: Any) -> None:
        rs.codex_record_write(self.home, self.state.slug, "ui", self.tmp / "scratch" / "codex-ui.md", **fields)


def test_codex_second_run_returns_the_completed_review(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = Fake(tmp_path, monkeypatch)
    first = fake.run()
    assert first["status"] == "completed", first["reason"]
    assert first["repeat"] is False and first["adopted"] is False
    assert fake.record()["outcome"] == "completed" and fake.record()["job"] == JOB
    second = fake.run()
    assert second["status"] == "completed" and second["repeat"] is True and second["job"] == JOB
    assert second["minutes"] == first["minutes"] and second["reason"] is None
    assert (tmp_path / "scratch" / "codex-ui.md").read_text(encoding="utf-8").strip() == "OK"
    assert fake.jobs() == 1


def test_codex_second_run_copies_the_findings_to_a_new_out(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = Fake(tmp_path, monkeypatch)
    assert fake.run()["status"] == "completed"
    second = fake.run("again-elsewhere.md")
    assert second["status"] == "completed" and second["repeat"] is True
    assert second["out"] == (tmp_path / "scratch" / "again-elsewhere.md").as_posix()
    assert (tmp_path / "scratch" / "again-elsewhere.md").read_text(encoding="utf-8").strip() == "OK"
    assert Path(fake.record()["out"]).name == "again-elsewhere.md", "the watcher reads the new file"
    assert fake.jobs() == 1
    # the findings file of the first attempt is gone: the review cannot be returned again
    (tmp_path / "scratch" / "again-elsewhere.md").unlink()
    third = fake.run("third.md")
    assert third["status"] == "failed" and "gone" in third["reason"] and fake.jobs() == 1


@pytest.mark.parametrize("mode,outcome,reason", [
    ("failed", "failed", "job failed"), ("hang", "timeout", "timeout after"),
    ("task-timeout", "failed", "task exited 124"), ("empty", "failed", "no job id"),
    ("crash", None, "task exited 2"), ("no-companion", None, "companion not found"),
    ("prompt-not-written", None, "prompt file not written"),
])
def test_codex_second_run_after_a_failure_starts_no_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str, outcome: str | None, reason: str
) -> None:
    if mode in ("task-timeout", "empty", "crash", "no-companion", "prompt-not-written"):
        # a failure before a job id: spent when a paid job may exist (task timed out, or no id printed),
        # open when nothing started (task exited with an error, companion not found, prompt file not written)
        fake = Fake(tmp_path, monkeypatch, "empty" if mode == "empty" else "crash" if mode == "crash" else "completed")
        if mode == "task-timeout":
            monkeypatch.setenv("FAKE_CODEX_HANG_AT", "task")
            monkeypatch.setattr(rs, "CODEX_CALL_TIMEOUT_S", 1.0)
        if mode == "no-companion":
            monkeypatch.setenv("ROADMAP_CODEX_CMD", f"{sys.executable} {tmp_path / 'missing.mjs'}")
        if mode == "prompt-not-written":
            blocker = tmp_path / "afile"  # a regular file where the out path's folder must be: the prompt cannot be written
            blocker.write_text("x", encoding="utf-8")
            first = rs.codex_run(fake.state, fake.tmp, "ui", blocker / "codex-ui.md")
            assert fake.jobs() == 0
        else:
            first = fake.run()
        assert first["status"] == "failed" and first["job"] is None and reason in first["reason"], first
        assert fake.record().get("outcome") == outcome and "job" not in fake.record()
        monkeypatch.delenv("FAKE_CODEX_HANG_AT", raising=False)
        monkeypatch.setenv("ROADMAP_CODEX_CMD", f"{sys.executable} {FAKE_COMPANION}")
        fake.mode("completed")
        second = fake.run()
        if outcome:
            assert second["status"] == "failed" and second["reason"] == first["reason"] and second["job"] is None
            assert fake.jobs() == 0
            again = fake.run(again=True)  # `again` still starts a new attempt
            assert again["status"] == "completed" and fake.jobs() == 1
        else:
            assert second["status"] == "completed" and second["job"] == JOB and fake.jobs() == 1
        return
    fake = Fake(tmp_path, monkeypatch, mode)
    # `failed` must not race the limit on a loaded machine; `hang` needs a short limit to time out
    first = fake.run(timeout_min=0.005 if mode == "hang" else 1)
    assert first["status"] == ("failed" if outcome == "failed" else "timeout") and first["reason"].startswith(reason)
    assert fake.record()["outcome"] == outcome
    fake.mode("completed")  # a companion that would now succeed must not be asked
    second = fake.run()
    assert second["status"] == "failed" and second["reason"] == first["reason"] and second["repeat"] is False
    assert second["job"] == JOB and fake.jobs() == 1


def test_codex_second_run_refused_by_the_log_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = Fake(tmp_path, monkeypatch)
    rs.append_log(fake.state, "codex ui: findings folded in")
    refused = fake.run()
    assert refused["status"] == "failed" and refused["job"] is None
    assert "codex ui: findings folded in" in refused["reason"]
    assert fake.jobs() == 0
    fake.state.sections["Log"] = ""
    rs.append_log(fake.state, "codex failed ui: no result")
    refused = fake.run()
    assert refused["status"] == "failed" and "codex failed ui: no result" in refused["reason"] and fake.jobs() == 0
    other = rs.codex_log_line(fake.state, "api")
    assert other is None, "another slice's line does not count"


def test_codex_second_run_takes_up_an_unfinished_job(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = Fake(tmp_path, monkeypatch)
    monkeypatch.setenv("FAKE_CODEX_COUNTER", str(tmp_path / "polls"))
    monkeypatch.setenv("FAKE_CODEX_RUNNING", "2")  # the job is still running for two polls
    monkeypatch.setenv("FAKE_CODEX_PID", str(os.getpid()))  # its worker is alive
    fake.write_record(job=JOB, started=time.time() - 60, limit_min=15)  # its planner died: no outcome
    result = fake.run("taken-up.md")
    assert result["status"] == "completed" and result["adopted"] is True and result["job"] == JOB
    assert (tmp_path / "scratch" / "taken-up.md").read_text(encoding="utf-8").strip() == "OK"
    assert fake.jobs() == 0 and not fake.cancels.exists()
    assert fake.record()["outcome"] == "completed" and Path(fake.record()["out"]).name == "taken-up.md"
    assert fake.run("later.md")["repeat"] is True and fake.jobs() == 0


def test_codex_dead_worker_is_cancelled_and_started_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = Fake(tmp_path, monkeypatch)
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    monkeypatch.setenv("FAKE_CODEX_COUNTER", str(tmp_path / "polls"))
    monkeypatch.setenv("FAKE_CODEX_RUNNING", "1")  # the first read: queued-like (running), then completed
    monkeypatch.setenv("FAKE_CODEX_PID", str(gone.pid))
    fake.write_record(job=JOB, started=time.time() - 60, limit_min=15)
    result = fake.run("fresh.md")
    assert result["status"] == "completed" and result["adopted"] is False and result["job"] == JOB
    assert fake.jobs() == 1, "exactly one new job"
    assert fake.cancels.read_text(encoding="utf-8").split() == [JOB]
    assert fake.record()["job"] == JOB and fake.record()["outcome"] == "completed"
    assert (tmp_path / "scratch" / "fresh.md").read_text(encoding="utf-8").strip() == "OK"
    # the record's window has long passed: the dead worker is still found and a new job gets the call's own limit
    (tmp_path / "b").mkdir()
    old = Fake(tmp_path / "b", monkeypatch)
    monkeypatch.setenv("FAKE_CODEX_COUNTER", str(tmp_path / "b" / "polls"))
    old.write_record(job=JOB, started=time.time() - 16 * 60, limit_min=15)
    result = old.run("expired.md")
    assert result["status"] == "completed", result["reason"]
    assert old.jobs() == 1, "exactly one new job"
    assert old.record()["job"] == JOB and old.record()["outcome"] == "completed"
    assert 14 < old.record()["limit_min"] <= 15, old.record()["limit_min"]  # minutes, not seconds
    assert result["adopted"] is False
    assert (tmp_path / "b" / "scratch" / "expired.md").read_text(encoding="utf-8").strip() == "OK"


def _dead_pid() -> int:
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    return gone.pid


@pytest.mark.parametrize("taken_up", [False, True])
@pytest.mark.parametrize("ends", ["timeout", "completed"])
def test_codex_running_job_is_never_judged_mid_poll(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ends: str, taken_up: bool
) -> None:
    # `running` with a dead worker pid on every read: no cancel before the limit, no second job
    fake = Fake(tmp_path, monkeypatch, "hang" if ends == "timeout" else "completed")
    monkeypatch.setenv("FAKE_CODEX_PID", str(_dead_pid()))
    if ends == "completed":
        monkeypatch.setenv("FAKE_CODEX_COUNTER", str(tmp_path / "polls"))
        monkeypatch.setenv("FAKE_CODEX_RUNNING", "4")  # four running reads, then completed
    if taken_up:
        monkeypatch.setenv("FAKE_CODEX_FAIL_FIRST_STATUS", str(tmp_path / "failed-once"))  # the pre-check reads nothing
        fake.write_record(job=JOB, started=time.time(), limit_min=15)
    began = time.monotonic()
    result = fake.run("running.md", timeout_min=0.03 if ends == "timeout" else 10)
    assert result["job"] == JOB and result["adopted"] is taken_up and fake.jobs() == (0 if taken_up else 1)
    if ends == "timeout":
        assert result["status"] == "timeout" and result["reason"].startswith("timeout after")
        assert time.monotonic() - began >= 1.5, "polled to the limit"
        assert fake.cancels.read_text(encoding="utf-8").split() == [JOB], "one cancel: the limit's"
    else:
        assert result["status"] == "completed", result["reason"]
        assert not fake.cancels.exists()
    assert fake.record()["outcome"] == ends


@pytest.mark.parametrize("taken_up", [False, True])
def test_codex_own_job_dead_while_queued_is_started_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, taken_up: bool
) -> None:
    fake = Fake(tmp_path, monkeypatch)
    monkeypatch.setenv("FAKE_CODEX_PID", str(_dead_pid()))
    monkeypatch.setenv("FAKE_CODEX_QUEUED_JOBS", "1")  # the first job never leaves the queue; the next one runs
    if taken_up:
        # a taken-up job (the pre-check reads nothing) found dead while queued by the poll: short limits, so a
        # code that does not judge a taken-up job's worker ends at the limit in seconds, not minutes
        monkeypatch.setattr(rs, "CODEX_CALL_TIMEOUT_S", 3)
        fake.started.write_text(JOB + "\n", encoding="utf-8")
        monkeypatch.setenv("FAKE_CODEX_FAIL_FIRST_STATUS", str(tmp_path / "failed-once"))
        fake.write_record(job=JOB, started=time.time(), limit_min=15)
        result = fake.run(timeout_min=0.15)
    else:
        result = fake.run(timeout_min=10)
    assert result["status"] == "completed", result["reason"]
    assert result["adopted"] is False and result["job"] == JOB
    assert fake.jobs() == 2, "exactly one more job"
    assert fake.cancels.read_text(encoding="utf-8").split() == [JOB]
    assert fake.record()["outcome"] == "completed"


@pytest.mark.parametrize("case", ["count", "late-poll", "late-take-up"])
def test_codex_queued_retries_are_bounded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    # S12: at most 2 new jobs per call, and none with under one call timeout of the call's own limit left
    if case == "count":
        _queued_retries_count(tmp_path, monkeypatch)
    else:
        _queued_retry_needs_one_call_timeout_left(tmp_path, monkeypatch, case.removeprefix("late-"))


def _queued_retries_count(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert rs.CODEX_QUEUED_RETRIES == 2
    fake = Fake(tmp_path, monkeypatch)
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    monkeypatch.setenv("FAKE_CODEX_PID", str(gone.pid))
    monkeypatch.setenv("FAKE_CODEX_QUEUED_JOBS", "99")  # every job's worker is dead while queued
    result = fake.run(timeout_min=10)
    assert result["status"] == "failed" and result["reason"] == "worker gone"
    assert fake.jobs() == 3, "the call's own job and at most 2 new ones"
    assert len(fake.cancels.read_text(encoding="utf-8").split()) == 3
    assert fake.record()["outcome"] == "failed" and fake.record()["reason"] == "worker gone"
    # a taken-up job whose worker is dead: the restart at the take-up check counts against the same bound
    (tmp_path / "b").mkdir()
    taken = Fake(tmp_path / "b", monkeypatch)
    taken.started.write_text("", encoding="utf-8")  # the fake reads the started log to answer queued
    monkeypatch.setenv("FAKE_CODEX_PID", str(gone.pid))
    monkeypatch.setenv("FAKE_CODEX_QUEUED_JOBS", "99")
    taken.write_record(job=JOB, started=time.time() - 60, limit_min=15)
    result = taken.run("b.md", timeout_min=10)
    assert result["status"] == "failed" and result["reason"] == "worker gone"
    assert taken.jobs() == 2, "exactly 2 new jobs: the take-up restart counts"
    assert taken.record()["outcome"] == "failed" and taken.record()["reason"] == "worker gone"


def _queued_retry_needs_one_call_timeout_left(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, at: str) -> None:
    # a taken-up job found dead while queued with under one call timeout of the call's own limit left:
    # no new job, the call ends `failed`, `worker gone`
    fake = Fake(tmp_path, monkeypatch)
    fake.started.write_text("", encoding="utf-8")
    monkeypatch.setenv("FAKE_CODEX_QUEUED_JOBS", "99")
    if at == "poll":
        monkeypatch.setenv("FAKE_CODEX_FAIL_FIRST_STATUS", str(tmp_path / "failed-once"))  # the pre-check reads nothing
    monkeypatch.setenv("FAKE_CODEX_PID", str(_dead_pid()))
    monkeypatch.setattr(rs, "CODEX_CALL_TIMEOUT_S", 40)  # 30 s of limit left: under one call timeout
    fake.write_record(job=JOB, started=time.time(), limit_min=15)
    result = fake.run("late.md", timeout_min=0.5)
    assert result["status"] == "failed" and result["reason"] == "worker gone"
    assert fake.jobs() == 0, "no job is started with less than one call timeout left"
    assert fake.cancels.read_text(encoding="utf-8").split() == [JOB]
    assert fake.record()["outcome"] == "failed" and fake.record()["reason"] == "worker gone"


def test_codex_taken_up_completed_job_is_read_after_its_window(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = Fake(tmp_path, monkeypatch)
    monkeypatch.setenv("FAKE_CODEX_STATUS_S", "2")  # the real companion's status latency
    fake.write_record(job=JOB, started=time.time() - 16 * 60, limit_min=15)
    result = fake.run("late.md", timeout_min=15)
    assert result["status"] == "completed", result["reason"]
    assert result["adopted"] is True and result["job"] == JOB
    assert (tmp_path / "scratch" / "late.md").read_text(encoding="utf-8").strip() == "OK"
    assert not fake.cancels.exists() and fake.jobs() == 0
    assert fake.record()["outcome"] == "completed"


def test_codex_take_up_without_a_pid_waits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = Fake(tmp_path, monkeypatch)
    monkeypatch.setenv("FAKE_CODEX_COUNTER", str(tmp_path / "polls"))
    monkeypatch.setenv("FAKE_CODEX_RUNNING", "1")  # running, naming no worker pid
    fake.write_record(job=JOB, started=time.time() - 60, limit_min=15)
    result = fake.run("taken-up.md")
    assert result["status"] == "completed" and result["adopted"] is True and result["job"] == JOB
    assert fake.jobs() == 0 and not fake.cancels.exists()


@pytest.mark.parametrize("hang_at", ["", "status", "cancel", "status,cancel", "dead-worker,cancel"])
def test_codex_taken_up_job_is_cancelled_at_the_first_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, hang_at: str
) -> None:
    if hang_at:
        _taken_up_job_with_hung_calls(tmp_path, monkeypatch, hang_at)
        return
    fake = Fake(tmp_path, monkeypatch, "hang")
    # started 8 s ago with a 10-second limit (one sixth of a minute): only the first limit counts,
    # not the longer one asked for now; the cancel comes 2 s into the call, not 4 s or more after that
    fake.write_record(job=JOB, started=time.time() - 8, limit_min=10 / 60)
    began = time.monotonic()
    result = fake.run(timeout_min=15)
    assert time.monotonic() - began < 5, "the first attempt's limit holds, not this call's"
    assert result["status"] == "timeout" and result["adopted"] is True and result["job"] == JOB
    assert fake.cancels.read_text(encoding="utf-8").split() == [JOB]
    assert fake.record()["outcome"] == "timeout" and fake.jobs() == 0
    again = fake.run()
    assert again["status"] == "failed" and again["reason"] == result["reason"] and fake.jobs() == 0


def _taken_up_job_with_hung_calls(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, hang_at: str) -> None:
    # S3 with S5's bound: a taken-up job whose first window ends in about 1 s, the call's own limit 3 s, and
    # companion calls that hang for ten minutes; the call timeout is twice the slack, so a take-up call given
    # more than the time left (three call timeouts, say) fails the bound even on a loaded machine
    limit_s, call_s = 3.0, 6.0
    dead = hang_at.startswith("dead-worker,")
    hang_at = hang_at.removeprefix("dead-worker,")
    fake = Fake(tmp_path, monkeypatch, "hang")
    monkeypatch.setenv("FAKE_CODEX_HANG_AT", hang_at)
    monkeypatch.setattr(rs, "CODEX_CALL_TIMEOUT_S", call_s)
    if dead:
        monkeypatch.setenv("FAKE_CODEX_PID", str(_dead_pid()))  # the pre-check finds the worker gone and cancels
    fake.write_record(job=JOB, started=time.time() - 9, limit_min=10 / 60)
    began = time.monotonic()
    result = fake.run(timeout_min=limit_s / 60)
    elapsed = time.monotonic() - began
    assert elapsed < limit_s + call_s + 5, f"{hang_at}: {elapsed:.1f}s"
    assert fake.jobs() == 0, "no new job"
    if dead:  # the cancel is cut at the limit, so there is no time to start a job again
        assert result["status"] == "failed" and result["reason"] == "worker gone" and result["adopted"] is False
    else:
        assert result["status"] == "timeout" and result["adopted"] is True and result["job"] == JOB, result
        assert fake.record()["outcome"] == "timeout"


def _again_through_the_command_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # `codex run ... --again` through the command line, so `_dispatch` must pass the flag on
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    monkeypatch.setenv("ROADMAP_CODEX_CMD", f"{sys.executable} {FAKE_COMPANION}")
    monkeypatch.setenv("FAKE_CODEX_MODE", "completed")
    started = tmp_path / "started.log"
    monkeypatch.setenv("FAKE_CODEX_STARTED", str(started))
    home = make_repo(tmp_path)
    rs.save_state(_codex_slice(home))
    out = tmp_path / "codex-ui.md"

    def jobs() -> int:
        return len(started.read_text(encoding="utf-8").split()) if started.is_file() else 0

    first = json.loads(run_cli(home, "codex", "run", "ui", "--out", str(out)).stdout)
    assert first["status"] == "completed" and first["repeat"] is False and jobs() == 1
    plain = json.loads(run_cli(home, "codex", "run", "ui", "--out", str(out)).stdout)
    assert plain["status"] == "completed" and plain["repeat"] is True and jobs() == 1, "no --again: no new job"
    again = json.loads(run_cli(home, "codex", "run", "ui", "--out", str(out), "--again").stdout)
    assert again["status"] == "completed" and again["repeat"] is False and jobs() == 2, "--again: a second job"


def _again_over_a_recorded_job(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # `--again` starts one new job whatever the recorded job is: unfinished with its worker alive, gone or
    # unnamed (never taken up, never judged by its worker), or ended failed or timed out
    cases: list[tuple[str, int | None, dict[str, Any]]] = [
        ("alive", os.getpid(), {}), ("dead", _dead_pid(), {}), ("no-pid", None, {}),
        ("failed", None, {"outcome": "failed", "reason": "job failed"}),
        ("timeout", None, {"outcome": "timeout", "reason": "timeout after 15 min"}),
    ]
    for name, pid, ended in cases:
        (tmp_path / name).mkdir()
        fake = Fake(tmp_path / name, monkeypatch)
        monkeypatch.setenv("FAKE_CODEX_COUNTER", str(tmp_path / name / "polls"))
        monkeypatch.setenv("FAKE_CODEX_RUNNING", "1")  # the first read is `running`, then `completed`
        if pid is None:
            monkeypatch.delenv("FAKE_CODEX_PID", raising=False)
        else:
            monkeypatch.setenv("FAKE_CODEX_PID", str(pid))
        fake.write_record(job=JOB, started=time.time() - 60, limit_min=15, **ended)
        result = fake.run("again.md", again=True)
        assert result["status"] == "completed", f"{name}: {result}"
        assert result["adopted"] is False and result["repeat"] is False and result["job"] == JOB, name
        assert fake.jobs() == 1, f"{name}: exactly one new job"
        assert fake.record()["outcome"] == "completed", name
        assert (tmp_path / name / "scratch" / "again.md").read_text(encoding="utf-8").strip() == "OK", name


@needs_git
def test_codex_again_starts_a_new_attempt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = Fake(tmp_path, monkeypatch)
    assert fake.run()["status"] == "completed" and fake.jobs() == 1
    again = fake.run(again=True)
    assert again["status"] == "completed" and again["repeat"] is False and again["adopted"] is False
    assert fake.jobs() == 2
    # whatever the record says: a failed one, and a Log line, do not stop it
    fake.mode("failed")
    assert fake.run(again=True)["status"] == "failed" and fake.jobs() == 3
    fake.mode("completed")
    rs.append_log(fake.state, "codex failed ui: no result")
    assert fake.run()["status"] == "failed" and fake.jobs() == 3
    assert fake.run(again=True)["status"] == "completed" and fake.jobs() == 4
    (tmp_path / "cli").mkdir()
    _again_through_the_command_line(tmp_path / "cli", monkeypatch)
    (tmp_path / "recorded").mkdir()
    _again_over_a_recorded_job(tmp_path / "recorded", monkeypatch)


def test_codex_record_of_the_released_version_allows_a_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = Fake(tmp_path, monkeypatch)
    # the released version kept only `out` and `written`
    path = rs.codex_record_path(fake.home, fake.state.slug, "ui")
    path.write_text(json.dumps({"out": (tmp_path / "scratch" / "codex-ui.md").as_posix(), "written": 1.0}), encoding="utf-8")
    result = fake.run()
    assert result["status"] == "completed" and result["repeat"] is False and fake.jobs() == 1
    # a record that cannot be read allows one too
    path.write_text("not json", encoding="utf-8")
    assert fake.run()["status"] == "completed" and fake.jobs() == 2


def test_codex_record_has_job_and_start_before_the_first_poll(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = Fake(tmp_path, monkeypatch, "hang")
    seen: list[dict[str, Any]] = []
    real = rs._companion

    def spy(args: list[str], timeout_s: float, cwd: Path | None = None) -> tuple[int, str, str]:
        if args[0] == "status" and not seen:
            seen.append(fake.record())
        return real(args, timeout_s, cwd)

    monkeypatch.setattr(rs, "_companion", spy)
    fake.run(timeout_min=0.005)
    assert seen[0]["job"] == JOB and seen[0]["limit_min"] == 0.005 and "outcome" not in seen[0]
    assert abs(seen[0]["started"] - time.time()) < 60


def test_companion_calls_run_without_msys_path_conversion(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_codex(monkeypatch, "completed")
    monkeypatch.delenv("MSYS_NO_PATHCONV", raising=False)
    monkeypatch.delenv("MSYS2_ARG_CONV_EXCL", raising=False)
    out = tmp_path / "env.txt"
    monkeypatch.setenv("FAKE_CODEX_ENV_OUT", str(out))
    code, _, _ = rs._companion(["cancel", JOB], 30)
    assert code == 0
    assert out.read_text(encoding="utf-8").split() == ["MSYS_NO_PATHCONV=1", "MSYS2_ARG_CONV_EXCL=*"]


def test_codex_default_limit_is_15_minutes() -> None:
    import inspect

    assert inspect.signature(rs.codex_run).parameters["timeout_min"].default == 15
    parser = rs.build_parser()
    assert parser.parse_args(["codex", "run", "ui", "--out", "x.md"]).timeout_min == 15.0


def test_codex_precheck_restart_keeps_the_calls_own_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # a take-up whose worker is dead at the pre-check, the cancel hangs, the new job's worker lives and runs on
    # the restart needs one call timeout left after the cancel, so the limit is wide enough to allow it
    limit_s, call_s = 12.0, 3.0
    fake = Fake(tmp_path, monkeypatch, "hang")
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    monkeypatch.setenv("FAKE_CODEX_PID", str(gone.pid))
    monkeypatch.setenv("FAKE_CODEX_HANG_AT", "cancel")
    monkeypatch.setattr(rs, "CODEX_CALL_TIMEOUT_S", call_s)
    real = rs._companion

    def spy(args: list[str], timeout_s: float, cwd: Path | None = None) -> tuple[int, str, str]:
        result = real(args, timeout_s, cwd)
        if args[0] == "cancel":
            os.environ["FAKE_CODEX_PID"] = str(os.getpid())  # the new job's worker is alive
        return result

    monkeypatch.setattr(rs, "_companion", spy)
    fake.write_record(job=JOB, started=time.time() - 60, limit_min=15)
    began = time.monotonic()
    result = fake.run("fresh.md", timeout_min=limit_s / 60)
    elapsed = time.monotonic() - began
    assert elapsed < limit_s + call_s + 5, f"{elapsed:.1f}s"
    assert result["status"] == "timeout", result
    assert fake.jobs() == 1, "the restart started one job, kept to the call's own limit"


def _restarted_job_gets_the_time_left(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, where: str) -> None:
    # A job restarted after a dead worker (at the take-up check, or by the queued retry in a poll) runs to the
    # call's own limit, not to a fresh full limit. Every cancel hangs for one call timeout, and the restart needs
    # one call timeout left, so the limit leaves 17 s after the first hang. A restart that ran a full limit from
    # the end of that hang would end 6 s past the bound; the real run ends 5 s inside it.
    limit_s, call_s = 28.0, 11.0
    fake = Fake(tmp_path, monkeypatch, "hang")  # the restarted job runs for ever, until the limit cancels it
    monkeypatch.setenv("FAKE_CODEX_PID", str(_dead_pid()))
    monkeypatch.setenv("FAKE_CODEX_HANG_AT", "cancel")
    monkeypatch.setattr(rs, "CODEX_CALL_TIMEOUT_S", call_s)
    if where == "poll":
        monkeypatch.setenv("FAKE_CODEX_QUEUED_JOBS", "1")  # the call's own job: queued, its worker gone
    else:
        fake.write_record(job=JOB, started=time.time() - 60, limit_min=15)  # a take-up; its worker is gone
    real = rs._companion
    restarted = {"at": False}

    def spy(args: list[str], timeout_s: float, cwd: Path | None = None) -> tuple[int, str, str]:
        if restarted["at"] and args[0] == "status":  # fail at once, not after a long run, when the limit is wrong
            given_s = fake.record()["limit_min"] * 60
            assert given_s <= limit_s - call_s + 0.5, f"{where}: the restarted job was given {given_s:.1f}s"
        result = real(args, timeout_s, cwd)
        if args[0] == "cancel" and not restarted["at"]:  # the new job's worker lives and runs
            restarted["at"] = True
            os.environ["FAKE_CODEX_PID"] = str(os.getpid())
            os.environ["FAKE_CODEX_QUEUED_JOBS"] = "0"
        return result

    monkeypatch.setattr(rs, "_companion", spy)
    began = time.monotonic()
    result = fake.run("restart.md", timeout_min=limit_s / 60)
    elapsed = time.monotonic() - began
    assert elapsed < limit_s + call_s + 5, f"{where}: {elapsed:.1f}s"
    assert result["status"] == "timeout" and result["adopted"] is False, result
    assert fake.jobs() == (1 if where == "take-up" else 2), "one new job"
    # the restart began after the hung cancel: its limit is the time left of the call's, not the full limit
    restart_s = fake.record()["limit_min"] * 60
    assert call_s <= restart_s <= limit_s - call_s + 0.5, f"{where}: the restarted job was given {restart_s:.1f}s"


def _taken_up_job_ends_at_the_calls_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # a taken-up job whose first window ends 37 s after this call's limit: the call ends at its own limit
    limit_s, call_s = 3.0, 10.0
    fake = Fake(tmp_path, monkeypatch, "hang")
    monkeypatch.setenv("FAKE_CODEX_PID", str(os.getpid()))  # the worker lives: the job is polled
    monkeypatch.setattr(rs, "CODEX_CALL_TIMEOUT_S", call_s)
    fake.write_record(job=JOB, started=time.time(), limit_min=40 / 60)
    began = time.monotonic()
    result = fake.run("beyond.md", timeout_min=limit_s / 60)
    elapsed = time.monotonic() - began
    assert elapsed < limit_s + call_s + 5, f"{elapsed:.1f}s"
    assert result["status"] == "timeout" and result["adopted"] is True and result["job"] == JOB, result
    assert fake.cancels.read_text(encoding="utf-8").split() == [JOB] and fake.jobs() == 0


@pytest.mark.parametrize(
    "hang_at", ["task", "status", "result", "cancel", "status,cancel", "restart-take-up", "restart-poll", "take-up-beyond-limit"]
)
def test_codex_hang_at_each_call_stays_within_the_bound(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, hang_at: str
) -> None:
    if hang_at.startswith("restart-"):
        _restarted_job_gets_the_time_left(tmp_path, monkeypatch, hang_at.removeprefix("restart-"))
        return
    if hang_at == "take-up-beyond-limit":
        _taken_up_job_ends_at_the_calls_limit(tmp_path, monkeypatch)
        return
    # the call timeout is twice the slack, so a second call past the limit fails the bound even on a loaded machine
    limit_s, call_s = 3.0, 10.0
    # `status,cancel`: a status poll that hangs must be cut at the limit, so only the cancel runs past it
    fake = Fake(tmp_path, monkeypatch, "hang" if hang_at in ("cancel", "status,cancel") else "completed")
    monkeypatch.setenv("FAKE_CODEX_HANG_AT", hang_at)
    monkeypatch.setattr(rs, "CODEX_CALL_TIMEOUT_S", call_s)
    began = time.monotonic()
    result = fake.run(timeout_min=limit_s / 60)
    elapsed = time.monotonic() - began
    assert elapsed < limit_s + call_s + 5, f"{hang_at}: {elapsed:.1f}s"
    if hang_at == "task":
        assert result["status"] == "failed" and result["job"] is None
    elif hang_at == "result":
        assert result["status"] == "failed" and result["reason"] == "result exited 124"
    else:  # a status call cut at the limit, or a cancel that hangs: the run ends as a timeout
        assert result["status"] == "timeout", result["reason"]


def test_codex_run_reports_its_minutes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = Fake(tmp_path, monkeypatch)
    real = time.time
    clock = {"now": real()}
    monkeypatch.setattr(rs.time, "time", lambda: clock["now"])
    real_companion = rs._companion

    def spy(args: list[str], timeout_s: float, cwd: Path | None = None) -> tuple[int, str, str]:
        if args[0] == "status":
            clock["now"] += 61  # the job ran just over one minute
        return real_companion(args, timeout_s, cwd)

    monkeypatch.setattr(rs, "_companion", spy)
    result = fake.run()
    assert result["status"] == "completed" and result["minutes"] == 2
    assert fake.record()["minutes"] == 2
    assert fake.run()["minutes"] == 2
    # a run that never got a job has no minutes
    (tmp_path / "b").mkdir()
    assert Fake(tmp_path / "b", monkeypatch, "crash").run()["minutes"] is None


@needs_git
def test_codex_log_line_carries_minutes_and_old_line_reads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = Fake(tmp_path, monkeypatch)
    rec = fake.run()  # a record with minutes, before any codex Log line stops a run
    assert rec["status"] == "completed"
    old = "- 2026-11-30 10:00 codex ui: folded 2, rejected 1"
    new = "- 2026-11-30 10:01 codex failed api: timeout after 15 min (15 min)"
    fake.state.sections["Log"] = f"{old}\n{new}"
    assert rs.codex_results(fake.state) == {"ui": "folded 2, rejected 1", "api": "failed: timeout after 15 min"}
    assert rs.codex_minutes(fake.state) == {"api": 15}
    assert rs.codex_log_line(fake.state, "api") == "codex failed api: timeout after 15 min (15 min)"
    assert rs.codex_log_line(fake.state, "ui") == "codex ui: folded 2, rejected 1"
    fake.state.sections["Log"] = "- 2026-11-30 10:00 codex ui: folded 2 (3 min)\n- 2026-11-30 10:05 codex ui: off"
    assert rs.codex_results(fake.state) == {"ui": "off"} and rs.codex_minutes(fake.state) == {}
    # the writer: `record_report` appends the record's minutes, and only when it holds some
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    (tmp_path / "w").mkdir()
    home = make_repo(tmp_path / "w")
    state = make_state(home)
    parsed = rs.parse_report(REPORTS["planner"], "planner")
    assert rs.record_report(home, "planner", parsed, None) is True
    assert rs.load_state(home, None).sections["Log"].splitlines()[-1].endswith("codex ui: folded 2, rejected 1")
    rs.codex_record_write(home, state.slug, "ui", tmp_path / "w" / "codex-ui.md", job=JOB, minutes=9)
    assert rs.record_report(home, "planner", parsed, None) is True
    written = rs.load_state(home, None)
    assert written.sections["Log"].splitlines()[-1].endswith("codex ui: folded 2, rejected 1 (9 min)")
    assert rs.codex_minutes(written) == {"ui": 9}


@needs_git
def test_report_appends_the_records_minutes_to_the_codex_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    state = make_state(home)
    report = tmp_path / "planner.md"
    report.write_text(REPORTS["planner"], encoding="utf-8")
    parsed = rs.parse_report(REPORTS["planner"], "planner")
    assert rs.record_report(home, "planner", parsed, None) is True  # no record: the old line
    assert rs.load_state(home, None).sections["Log"].splitlines()[-1].endswith("codex ui: folded 2, rejected 1")
    rs.codex_record_write(home, state.slug, "ui", tmp_path / "codex-ui.md", job=JOB, minutes=7)
    assert rs.record_report(home, "planner", parsed, None) is True
    final = rs.load_state(home, None)
    assert final.sections["Log"].splitlines()[-1].endswith("codex ui: folded 2, rejected 1 (7 min)")
    assert rs.codex_results(final)["ui"] == "folded 2, rejected 1" and rs.codex_minutes(final) == {"ui": 7}


def test_log_refuses_the_codex_line() -> None:
    for text in ("codex ui: folded 2", "codex failed ui: no result", "  codex api-2: off"):
        with pytest.raises(rs.RoadmapError, match="starts like a line a subcommand owns"):
            rs.check_log_text(text)
    for text in ("codex review went well", "codex: off", "the codex ui: line"):
        assert rs.check_log_text(text) == text


# --------------------------------------------------------------------------
# the integration tip's verdict: `integrate tip` (step 6, slice 2, task 6)
# --------------------------------------------------------------------------


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, encoding="utf-8", errors="replace", check=True
    ).stdout.strip()


class Wave:
    """A home on `merge-policy=integrate` with one wave of slices, an `origin`, and the integration branch
    checked out in its own worktree. `merge(id)` merges that slice's branch there with `--no-ff` and returns the
    merge commit's full sha; `run_output(...)` writes a pytest-style output file. `outsider` is a slice of wave 2
    (planned after the first slice), so it is in no merge order of wave 1. Reused for waves of 1 to 9 slices."""

    def __init__(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, slices: tuple[str, ...] = ("s1", "s2", "s3"),
        planted: tuple[str, ...] = (),
    ) -> None:
        monkeypatch.setenv("ROADMAP_NO_GH", "1")
        monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
        self.tmp = tmp_path
        self.ids = slices
        self.home = make_repo(tmp_path)
        rows = [
            {"id": sid, "title": sid, "lane": "repo", "depends_on": [], "plan_after": "", "size": "S", "lead": "agent"}
            for sid in slices
        ]
        rows.append({"id": "outsider", "title": "Later wave", "lane": "repo", "depends_on": [], "plan_after": slices[0],
                     "size": "S", "lead": "agent"})
        state = rs.init_state("demo", self.home, {"concurrency": 2, "slices": rows, "gates": []})
        state.path = self.home / rs.STATE_DIR / "demo.md"
        state.header["merge-policy"] = "integrate"
        self.branch = rs.integration_target(state, self.home)["branch"]
        self.worktree = tmp_path / "integrate-demo"  # a name the wave's integration folder may have
        state.header["integration-worktree"] = self.worktree.as_posix()
        rs.save_state(state)
        _git(self.home, "worktree", "add", "-q", str(self.worktree), "-b", self.branch, "origin/main")
        # every slice branch is one commit on origin/main, made by one `git fast-import`; a slice in `planted` has
        # its failure marker in that commit. `scratch(sid)` gives a slice a worktree when a test must commit more.
        base = _git(self.home, "rev-parse", "origin/main")
        stream = bytearray()
        self.files: dict[str, dict[str, str]] = {}
        for number, sid in enumerate((*slices, "outsider")):
            self.files[sid] = {f"{sid}.txt": f"{sid}\n", **({f"bad-{sid}.txt": "bad\n"} if sid in planted else {})}
            message = f"{sid} work".encode()
            stream += b"commit refs/heads/feature/%b\nmark :%d\ncommitter t <t@example.com> %d +0000\ndata %d\n%b\nfrom %b\n" % (
                sid.encode(), number + 1, 1700000000 + number, len(message), message, base.encode())
            stream += self._files_stream(self.files[sid])
        marks = _fast_import(self.home, bytes(stream), tmp_path / "marks-slices.txt")
        self.sha = {sid: marks[number + 1] for number, sid in enumerate((*slices, "outsider"))}

    @staticmethod
    def _files_stream(files: dict[str, str]) -> bytes:
        return b"".join(b"M 644 inline %b\ndata %d\n%b\n" % (name.encode(), len(text), text.encode()) for name, text in files.items())

    def merge_many(self, sids: tuple[str, ...] | None = None) -> dict[str, str]:
        """`merge` of each slice in turn, made by one `git fast-import` (a merge commit with the slice's head as its
        second parent) and one `reset --hard`; returns each merge's full sha."""
        sids = self.ids if sids is None else sids
        previous = self.head()
        stream = bytearray()
        for number, sid in enumerate(sids):
            message = f"merge {sid}".encode()
            stream += b"commit refs/heads/%b\nmark :%d\ncommitter t <t@example.com> %d +0000\ndata %d\n%b\nfrom %b\nmerge %b\n" % (
                self.branch.encode(), number + 1, 1700001000 + number, len(message), message, previous.encode(),
                self.sha[sid].encode())
            stream += self._files_stream(self.files[sid])
            previous = f"@{number + 1}"  # replaced below: `from` takes a mark in the same stream
        text = bytes(stream).replace(b"from @", b"from :")
        marks = _fast_import(self.home, text, self.tmp / "marks-merges.txt")
        _git(self.worktree, "reset", "-q", "--hard")
        return {sid: marks[number + 1] for number, sid in enumerate(sids)}

    def scratch(self, sid: str) -> Path:
        """A worktree on slice `sid`'s branch, made when a test first needs to commit to it."""
        path = self.tmp / f"slice-{sid}"
        if not path.exists():
            _git(self.home, "worktree", "add", "-q", str(path), f"feature/{sid}")
        return path

    def merge(self, sid: str) -> str:
        _git(self.worktree, "merge", "-q", "--no-ff", f"feature/{sid}", "-m", f"merge {sid}")
        return _git(self.worktree, "rev-parse", "HEAD")

    def merge_all(self) -> str:
        tip = ""
        for sid in self.ids:
            tip = self.merge(sid)
        return tip

    def head(self) -> str:
        loose = self.home / ".git" / "refs" / "heads" / Path(*self.branch.split("/"))
        if loose.is_file():  # one file read in place of a git call
            return loose.read_text(encoding="utf-8").strip()
        return _git(self.home, "rev-parse", f"refs/heads/{self.branch}")

    def state(self) -> rs.State:
        return rs.load_state(self.home, None)

    def baseline(self, *ids: str) -> None:
        state = self.state()
        state.header["baseline-failures"] = ", ".join(ids)
        rs.save_state(state)

    def log_line(self, text: str) -> None:
        state = self.state()
        rs.append_log(state, text)
        rs.save_state(state)

    def flaky(self, sid: str, *ids: str) -> None:
        self.log_line(f"flaky {sid}: {', '.join(ids)}")

    def run_output(self, *failing: str, extra: tuple[str, ...] = (), name: str = "run.txt") -> Path:
        lines = ["collected 40 items", *extra, *[f"FAILED {item} - AssertionError" for item in failing],
                 f"{len(failing)} failed, {40 - len(failing)} passed"]
        path = self.tmp / name
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    @staticmethod
    def exit_of(path: Path, code: int | None) -> int:
        """The exit status the run behind `path` would have had: `code`, else 1 when it lists a failure, else 0 (the
        commands refuse a verdict without a status, so the helpers give one)."""
        if code is not None:
            return code
        return 1 if "FAILED " in path.read_text(encoding="utf-8") else 0

    def tip(self, path: Path, code: int | None = None) -> subprocess.CompletedProcess[str]:
        return run_cli(self.home, "integrate", "tip", "--from", str(path), "--exit", str(self.exit_of(path, code)))

    def plant(self, sid: str) -> None:
        """Make slice `sid`'s branch fail: its checkout shows the id `tests/t.py::t_<sid>`."""
        scratch = self.scratch(sid)
        (scratch / f"bad-{sid}.txt").write_text("bad\n", encoding="utf-8")
        _git(scratch, "add", f"bad-{sid}.txt")
        _git(scratch, "commit", "-q", "-m", f"{sid} plants a failure")

    def run_at(self, sha: str, name: str, checkout: bool = False) -> tuple[Path, int]:
        """A simulated check run at `sha`: the failing ids are those of the planted markers in that commit's tree. With
        `checkout` the commit is checked out detached in the integration worktree and the markers are read there, the
        branch checked out again afterwards; without it the tree is listed (one git call, no checkout)."""
        if checkout:
            _git(self.worktree, "checkout", "-q", "--detach", sha)
            names = sorted(p.name for p in self.worktree.glob("bad-*.txt"))
            _git(self.worktree, "checkout", "-q", self.branch)
        else:
            names = sorted(n for n in _git(self.home, "ls-tree", "--name-only", sha).splitlines() if n.startswith("bad-"))
        ids = [f"tests/t.py::t_{Path(n).stem.removeprefix('bad-')}" for n in names]
        return self.run_output(*ids, name=name), (1 if ids else 0)

    # the in-process calls load the state from disk each time, as the command does; the `cli_` ones and `tip` and
    # `probe` run the command itself
    def tip_now(self, path: Path, code: int | None = None) -> dict[str, Any]:
        return rs.integrate_tip(self.state(), self.home, "main", path, self.exit_of(path, code))

    def red_tip(self) -> dict[str, Any]:
        out, code = self.run_at(self.head(), "tip-run.txt")
        return self.tip_now(out, code)

    def probe_now(self, sha: str, path: Path, code: int | None = None) -> dict[str, Any]:
        return rs.integrate_probe(self.state(), self.home, "main", sha, path, self.exit_of(path, code))

    def probe(self, sha: str, path: Path, code: int | None = None) -> subprocess.CompletedProcess[str]:
        return run_cli(self.home, "integrate", "probe", "--at", sha, "--from", str(path), "--exit", str(self.exit_of(path, code)))

    def steps(self) -> dict[str, Any]:
        return rs.integrate_steps(self.state(), self.home, "main")

    def cli_steps(self) -> dict[str, Any]:
        return _payload(run_cli(self.home, "integrate", "steps"))

    def drive_search(
        self, asked: list[str] | None = None, stop_after: int | None = None, checkout: bool = False,
    ) -> dict[str, Any]:
        """Follow `probe_at` until a culprit is written (or `stop_after` probes were made in this call): each
        probe is simulated at the asked commit, and its result names the next one. `asked` collects the probed shas;
        one is never asked twice. The state is read from disk for each call; returns the steps read at the end."""
        asked = [] if asked is None else asked
        made = 0
        view = self.steps()
        due, culprit = view["probe_at"], view["culprit"]
        while culprit is None and due is not None and made != stop_after:
            sha = due["sha"]
            assert sha not in asked, f"{sha} was probed twice"
            asked.append(sha)
            out, code = self.run_at(sha, f"probe-run-{len(asked)}.txt", checkout)
            result = self.probe_now(sha, out, code)
            due, culprit = result["probe_at"], result["culprit"]
            made += 1
            assert len(asked) <= 12, "the search does not end"
        return self.steps()

    def step(
        self, kind: str, sid: str | None = None, via: str | None = None, pr: int | None = None,
        sha: str | None | bool = True,
    ) -> None:
        """One `integrate step` of wave 1, written in-process. A `checks-` step carries the integration branch's head,
        as the command line writes it (`sha=False`: a line with none, as step 4 and the released version wrote)."""
        state = self.state()
        if sha is True:
            sha = self.head() if kind.startswith("checks-") else None
        rs.integrate_step(state, "1", kind, sid, via=via, pr=pr, sha=sha or None)
        rs.save_state(state)

    def round_start(self, attempt: int) -> None:
        self.log_line(f"agent integrator-w1 started: role=integrator attempt={attempt}")

    def round_end(self, attempt: int, outcome: str = "done") -> None:
        self.log_line(f"agent integrator-w1 ended: outcome={outcome} attempt={attempt}")

    def commit_empty(self, message: str) -> None:
        _git(self.worktree, "commit", "-q", "--allow-empty", "-m", message)

    def log(self) -> list[str]:
        return self.state().sections["Log"].splitlines()

    def runfile(self) -> Path:
        return rs.roadmap_runfiles(self.state(), self.home) / "integrate-w1-tip.txt"


def _fast_import(home: Path, stream: bytes, marks_file: Path) -> dict[int, str]:
    """Run `git fast-import` on `stream`; the full sha of every `mark :<n>` it made, by `n`."""
    subprocess.run(
        ["git", "fast-import", "--quiet", f"--export-marks={marks_file}"], cwd=home, input=stream, check=True,
        capture_output=True,
    )
    return {int(line.split()[0][1:]): line.split()[1] for line in marks_file.read_text(encoding="utf-8").splitlines()}


def _payload(done: subprocess.CompletedProcess[str]) -> dict[str, Any]:
    assert done.returncode == 0, done.stdout + done.stderr
    return json.loads(done.stdout)


def _refused(done: subprocess.CompletedProcess[str]) -> str:
    assert done.returncode == 1, done.stdout + done.stderr
    return str(json.loads(done.stdout)["error"])


@needs_git
def test_integrate_tip_green_writes_the_wave_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wave = Wave(tmp_path, monkeypatch)
    wave.merge("s1")
    wave.merge("s2")
    tip = wave.merge("s3")
    assert wave.head() == tip and len(tip) == 40
    wave.baseline("tests/old.py::t_old")  # a known failure of the trunk: the run shows it, and the tip stays green
    out = wave.run_output("tests/old.py::t_old", extra=("all fine",))
    before = len(wave.log())
    payload = _payload(wave.tip(out, 1))
    line = wave.log()[-1]
    assert len(wave.log()) == before + 1
    assert re.fullmatch(rf"- \d{{4}}-\d\d-\d\d \d\d:\d\d integration wave 1: tip {tip} passed", line), line
    assert payload["verdict"] == "passed" and payload["sha"] == tip and payload["wave"] == 1
    assert payload["ids"] == [] and payload["log"] == f"integration wave 1: tip {tip} passed"
    assert payload["known"] == ["tests/old.py::t_old"] and "Tip failures" not in wave.state().path.read_text(encoding="utf-8")
    copied = wave.runfile()
    assert Path(payload["out"]) == copied and copied.is_file() and copied.name == "integrate-w1-tip.txt"
    assert copied.read_bytes() == out.read_bytes()
    assert wave.home not in copied.parents, "the copy lands in the data folder, outside the repository"
    # the reader: the tip is no step, and the wave's steps stay Log-only
    wave.log_line("integration wave 1: started")
    steps = rs.integration_steps(wave.state())
    assert steps is not None and steps["tip"] == {"sha": tip, "verdict": "passed", "ids": [], "no_id": False}
    assert [step["kind"] for step in steps["steps"]] == ["started"]
    # an id the baseline lacks makes the same run red, next to the known one
    new = _payload(wave.tip(wave.run_output("tests/old.py::t_old", "tests/new.py::t_new", name="new.txt"), 1))
    assert new["verdict"] == "failed" and new["ids"] == ["tests/new.py::t_new"] and new["known"] == ["tests/old.py::t_old"]
    assert wave.log()[-1].endswith(f"tip {tip} failed: tests/new.py::t_new")


@needs_git
def test_integrate_tip_red_writes_the_failed_line_and_copies_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wave = Wave(tmp_path, monkeypatch)
    tip = wave.merge_all()
    out = wave.run_output("tests/a.py::t1", "tests/b.py::t2[x;y]")
    payload = _payload(wave.tip(out, 1))
    assert wave.log()[-1].endswith(f"integration wave 1: tip {tip} failed: tests/a.py::t1, tests/b.py::t2[x;y]")
    assert payload["verdict"] == "failed" and payload["ids"] == ["tests/a.py::t1", "tests/b.py::t2[x;y]"]
    assert payload["out"] is None and not wave.runfile().exists()
    assert rs.integration_steps(wave.state()) is None, "a tip is no step: with no step line the reader reports none"
    wave.log_line("integration wave 1: started")
    assert rs.integration_steps(wave.state())["tip"] == {  # type: ignore[index]
        "sha": tip, "verdict": "failed", "ids": ["tests/a.py::t1", "tests/b.py::t2[x;y]"], "no_id": False}
    # a red at exit 0 with ids is red too
    again = _payload(wave.tip(wave.run_output("tests/c.py::t3", name="again.txt"), 0))
    assert again["verdict"] == "failed" and wave.log()[-1].endswith("failed: tests/c.py::t3")
    assert not wave.runfile().exists()


@needs_git
def test_integrate_tip_known_ids_go_under_flaky_and_are_not_red(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wave = Wave(tmp_path, monkeypatch)
    tip = wave.merge_all()
    wave.baseline("tests/old.py::t_old", "tests/old2.py::t_old2")
    payload = _payload(wave.tip(wave.run_output("tests/old.py::t_old", "tests/new.py::t_new"), 1))
    assert payload["known"] == ["tests/old.py::t_old"] and payload["ids"] == ["tests/new.py::t_new"]
    assert wave.log()[-1].endswith(f"tip {tip} failed: tests/new.py::t_new")
    section = wave.state().sections["Flaky"].splitlines()
    assert len(section) == 1 and section[0].endswith(" tests/old.py::t_old")
    # only known ids: green, and the Flaky entry is not doubled
    payload = _payload(wave.tip(wave.run_output("tests/old.py::t_old", name="known.txt"), 1))
    assert payload["verdict"] == "passed" and payload["known"] == ["tests/old.py::t_old"]
    assert wave.log()[-1].endswith(f"tip {tip} passed")
    assert len(wave.state().sections["Flaky"].splitlines()) == 1


@needs_git
def test_integrate_tip_subtracts_every_merged_slices_flaky_ids(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wave = Wave(tmp_path, monkeypatch)
    tip = wave.merge_all()
    wave.baseline("tests/old.py::t_old")
    wave.flaky("s1", "tests/a.py::flaky_one")
    wave.flaky("s3", "tests/c.py::flaky_three", "tests/c.py::flaky_three_b")
    wave.flaky("outsider", "tests/z.py::outside_flaky")  # a slice of wave 2: in no merge order of this wave
    # flaky ids of two different slices in one run: both are subtracted, the real failure stays
    out = wave.run_output("tests/old.py::t_old", "tests/a.py::flaky_one", "tests/c.py::flaky_three", "tests/n.py::real")
    payload = _payload(wave.tip(out, 1))
    assert payload["verdict"] == "failed" and payload["ids"] == ["tests/n.py::real"]
    assert payload["known"] == ["tests/old.py::t_old"], "a baseline id is no red id"
    assert payload["flaky"] == ["tests/a.py::flaky_one", "tests/c.py::flaky_three"]
    assert wave.log()[-1].endswith(f"tip {tip} failed: tests/n.py::real")
    # the first slice's id and the third slice's second id, alone: green, and the output is kept
    green = wave.run_output("tests/c.py::flaky_three_b", "tests/a.py::flaky_one", name="green.txt")
    payload = _payload(wave.tip(green, 1))
    assert payload["verdict"] == "passed" and payload["flaky"] == ["tests/c.py::flaky_three_b", "tests/a.py::flaky_one"]
    assert wave.runfile().read_bytes() == green.read_bytes()
    # a flaky id of a slice outside the wave's order is not subtracted
    outside = _payload(wave.tip(wave.run_output("tests/z.py::outside_flaky", name="out.txt"), 1))
    assert outside["verdict"] == "failed" and outside["ids"] == ["tests/z.py::outside_flaky"] and outside["flaky"] == []
    # a slice whose last flaky line says `none` subtracts nothing
    wave.flaky("s2", "tests/b.py::was_flaky")
    wave.flaky("s2", "none")
    cleared = _payload(wave.tip(wave.run_output("tests/b.py::was_flaky", name="cleared.txt"), 1))
    assert cleared["verdict"] == "failed" and cleared["ids"] == ["tests/b.py::was_flaky"]


@needs_git
def test_integrate_tip_without_an_id_is_red(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wave = Wave(tmp_path, monkeypatch)
    tip = wave.merge_all()
    out = wave.tmp / "noid.txt"
    out.write_text("Traceback (most recent call last):\nImportError: no module named x\n", encoding="utf-8")
    payload = _payload(wave.tip(out, 2))
    assert payload["verdict"] == "failed" and payload["ids"] == []
    assert wave.log()[-1].endswith(f"integration wave 1: tip {tip} failed: (no id)")
    assert payload["out"] is None and not wave.runfile().exists()
    wave.log_line("integration wave 1: started")
    assert rs.integration_steps(wave.state())["tip"] == {  # type: ignore[index]
        "sha": tip, "verdict": "failed", "ids": [], "no_id": True}


@needs_git
@pytest.mark.parametrize("code, text", [
    (127, "collected 0 items\n"),
    (127, "FAILED tests/old.py::t_old\n"),
    (1, "run.sh: line 3: pytest: command not found\n"),
])
def test_integrate_tip_could_not_start_records_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int, text: str
) -> None:
    wave = Wave(tmp_path, monkeypatch)
    wave.merge_all()
    wave.baseline("tests/old.py::t_old")
    out = wave.tmp / "dead.txt"
    out.write_text(text, encoding="utf-8")
    before = wave.state().path.read_bytes()
    message = _refused(wave.tip(out, code))
    assert "could not start" in message and "nothing was recorded" in message
    assert wave.state().path.read_bytes() == before, "no Log line, no Flaky entry"
    assert not wave.runfile().parent.exists(), "no copy, and no hand-off folder made for it"


@needs_git
def test_integrate_tip_refuses_an_uncommitted_change(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wave = Wave(tmp_path, monkeypatch)
    wave.merge_all()
    out = wave.run_output()
    path = wave.state().path
    before = path.read_bytes()
    for name, staged in (("unstaged", False), ("staged", True)):
        (wave.worktree / "s1.txt").write_text(f"{name} edit\n", encoding="utf-8")
        if staged:
            _git(wave.worktree, "add", "s1.txt")
        for message in (_refused(wave.tip(out, 0)), _refusal(wave.tip_now, out, 0)):
            assert "uncommitted" in message and "s1.txt" in message and "nothing was recorded" in message, (name, message)
        assert path.read_bytes() == before, f"{name}: the state file changed"
        assert not wave.runfile().parent.exists(), f"{name}: a copy or a hand-off folder was made"
        _git(wave.worktree, "checkout", "-q", "HEAD", "--", ".")  # discards the change, staged or not
    (wave.worktree / "check-report.txt").write_text("a check run writes its own files\n", encoding="utf-8")
    judged = _payload(wave.tip(out, 0))
    assert judged["verdict"] == "passed" and wave.log()[-1].endswith(f"tip {wave.head()} passed")


@needs_git
def test_tip_and_probe_refuse_without_an_exit_status(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wave = Wave(tmp_path, monkeypatch, planted=("s2",))
    wave.merge_many()
    path = wave.state().path
    before = path.read_bytes()
    clean = wave.run_output()
    for message in (
        _refused(run_cli(wave.home, "integrate", "tip", "--from", str(clean))),
        _refusal(rs.integrate_tip, wave.state(), wave.home, "main", clean, None),
    ):
        assert "--exit" in message and "nothing was recorded" in message, message
    assert path.read_bytes() == before and not wave.runfile().parent.exists()
    wave.red_tip()
    due = wave.steps()["probe_at"]["sha"]
    out, code = wave.run_at(due, "probe.txt")
    before = path.read_bytes()
    for message in (
        _refused(run_cli(wave.home, "integrate", "probe", "--at", due, "--from", str(out))),
        _refusal(rs.integrate_probe, wave.state(), wave.home, "main", due, out, None),
    ):
        assert "--exit" in message and "nothing was recorded" in message, message
    assert path.read_bytes() == before, "no probe line was written"
    assert _payload(wave.probe(due, out, code))["sha"] == due, "with its status the same probe is judged"


@needs_git
def test_next_is_close_after_the_landing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wave = Wave(tmp_path, monkeypatch)
    wave.merge_many()
    assert wave.tip_now(wave.run_output(), 0)["verdict"] == "passed"
    assert _next(wave) == "land"
    wave.step("opened", pr=4)
    assert _next(wave) == "land"
    assert _payload(run_cli(wave.home, "integrate", "record", "--pr", "4"))["pr"] == 4
    assert wave.steps()["landed"] == 4
    assert _next(wave) == "close", "a landed integration is not landed again"
    assert wave.cli_steps()["next"] == "close", "and through the command"
    wave.step("closed")
    assert _next(wave) is None
    wave.round_start(1)
    wave.round_end(1, "blocked")
    assert _next(wave) == "blocked"


@needs_git
def test_integrate_tip_refuses_a_detached_worktree_a_missing_worktree_and_other_policies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wave = Wave(tmp_path, monkeypatch)
    wave.merge_all()
    out = wave.run_output()
    path = wave.state().path
    before = path.read_bytes()
    _git(wave.worktree, "checkout", "-q", "--detach", "HEAD~1")  # a probe checkout
    message = _refused(wave.tip(out, 0))
    assert "not on" in message and "detached" in message
    assert path.read_bytes() == before and not wave.runfile().parent.exists()
    _git(wave.worktree, "checkout", "-q", wave.branch)
    assert _payload(wave.tip(out, 0))["sha"] == wave.head(), "the judged sha is the branch's"
    # per-slice policy: refused, nothing written
    state = wave.state()
    state.header["merge-policy"] = "per-slice"
    rs.save_state(state)
    before = path.read_bytes()
    assert "nothing to integrate" in _refused(wave.tip(out, 0))
    assert path.read_bytes() == before
    # the worktree is gone: refused
    state.header["merge-policy"] = "integrate"
    rs.save_state(state)
    _git(wave.home, "worktree", "remove", "--force", str(wave.worktree))
    before = path.read_bytes()
    assert "does not exist" in _refused(wave.tip(out, 0))
    assert path.read_bytes() == before


@needs_git
def test_integrate_tip_options(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wave = Wave(tmp_path, monkeypatch)
    wave.merge_all()
    out = wave.run_output()
    assert "needs --from" in _refused(run_cli(wave.home, "integrate", "tip"))
    for args in (("steps", "--from", str(out)), ("order", "--exit", "0"), ("record", "--pr", "3", "--exit", "0")):
        assert "--from and --exit go with integrate tip" in _refused(run_cli(wave.home, "integrate", *args))
    steps = _payload(run_cli(wave.home, "integrate", "steps"))
    assert steps["tip"] is None and steps["steps"] == []


LOG_REFUSED = (
    "integration wave 1: tip " + "a" * 40 + " passed",
    "integration wave 2: tip " + "a" * 40 + " failed: tests/a.py::t",
    "integration wave 1: probe s2 " + "b" * 40 + " passed",
    "integration wave 1: probe s2 " + "b" * 40 + " failed",
    "integration wave 1: culprit s2 " + "c" * 40,
    "integration wave 1: culprit fix commits " + "d" * 40,
    "baseline reused from integration wave 1 at " + "e" * 40,
    "  baseline reused from integration wave 2 at " + "e" * 40,
)


@needs_git
def test_log_refuses_the_new_integration_lines(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wave = Wave(tmp_path, monkeypatch)
    before = wave.state().path.read_bytes()
    for text in LOG_REFUSED:
        with pytest.raises(rs.RoadmapError, match="starts like a line a subcommand owns"):
            rs.check_log_text(text)
        done = run_cli(wave.home, "log", text)
        assert done.returncode == 1 and "starts like a line a subcommand owns" in json.loads(done.stdout)["error"], text
    assert wave.state().path.read_bytes() == before
    for text in ("baseline looked fine", "the baseline reused nothing", "tip of the wave passed", "wave 1 probe done"):
        assert rs.check_log_text(text) == text
        assert run_cli(wave.home, "log", text).returncode == 0, text
    assert wave.log()[-1].endswith("wave 1 probe done")


# --------------------------------------------------------------------------
# the search for the merge that turned the tip red: `integrate probe` (step 6, slice 2, task 7)
# --------------------------------------------------------------------------


def _id(sid: str) -> str:
    return f"tests/t.py::t_{sid}"


# 60 failing ids of about 70 characters: far more than one Log line (300 characters) can hold; one id of 350 characters
LONG_NAMES = tuple(f"t_module_{n:02d}_" + "x" * 52 for n in range(60))
HUGE_NAME = "t_" + "a" * 350


def _without_tip_failures(wave: Wave) -> None:
    """What a hand edit (or an older file) leaves: the state file with no `Tip failures` section."""
    path = wave.state().path
    text = path.read_text(encoding="utf-8")
    start = text.index("## Tip failures")
    path.write_text(text[:start] + text[text.index("## Map", start):], encoding="utf-8")
    assert "Tip failures" not in path.read_text(encoding="utf-8")
    wave.state()  # still reads


def _resolved_then_merged_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cut: bool) -> tuple[Wave, dict[str, str]]:
    """A slice merged twice, the first time resolved and checked green (a `conflict` step, or the cut's tip merged
    `--via` another slice), the second time plain, after the slice gained a failing commit. Returns the wave (the red
    tip is not run yet) and the merges' shas by name: `second` is the second merge of s2, the one to name."""
    tmp_path.mkdir()
    if not cut:
        wave = Wave(tmp_path, monkeypatch, ("s1", "s2", "s3", "s4"))
        wave.step("started")
        wave.merge("s1")
        first = wave.merge("s2")
        wave.step("conflict", "s2")
        wave.step("checks-passed", "s2")
        wave.plant("s2")
        return wave, {"first": first, "second": wave.merge("s2")}
    wave = Wave(tmp_path, monkeypatch, ("s1", "s2", "s3"))
    side = tmp_path / "cut"  # the cut: s2 as it was, merged into a side branch; s3 is cut from it (its `base-sha`)
    _git(wave.home, "worktree", "add", "-q", str(side), "-b", "cut", "origin/main")
    _git(side, "merge", "-q", "--no-ff", "--no-edit", "feature/s2")
    x = _git(side, "rev-parse", "HEAD")
    _git(wave.scratch("s3"), "merge", "-q", "--no-edit", "cut")
    state = wave.state()
    rs.slice_row(state, "s3")["base-sha"] = x
    rs.save_state(state)
    wave.plant("s2")  # `whole` is false: s2 gained a failing commit after the cut
    wave.step("started")
    wave.step("merging", "s1")
    wave.merge("s1")
    wave.step("merged", "s1")
    wave.step("merging", "s2")
    _git(wave.worktree, "merge", "-q", "--no-ff", "--no-edit", x)
    first = wave.head()
    wave.step("merged", "s2", via="s3")
    wave.step("checks-passed", "s2")
    wave.step("merging", "s2")
    second = wave.merge("s2")
    wave.step("merged", "s2")
    wave.step("merging", "s3")
    wave.merge("s3")
    wave.step("merged", "s3")
    return wave, {"first": first, "second": second}


def _refusal(call: Any, *args: Any) -> str:
    """The text of the `RoadmapError` an in-process call refuses with."""
    with pytest.raises(rs.RoadmapError) as caught:
        call(*args)
    return str(caught.value)


@needs_git
@pytest.mark.parametrize("position", range(1, 10))
def test_search_names_the_culprit_at_each_position_of_nine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, position: int
) -> None:
    ids = tuple(f"s{n}" for n in range(1, 10))
    culprit = f"s{position}"
    wave = Wave(tmp_path, monkeypatch, ids, planted=(culprit,))
    shas = wave.merge_many()
    tip = wave.red_tip()
    assert tip["verdict"] == "failed" and tip["ids"] == [_id(culprit)]
    asked: list[str] = []
    steps = wave.drive_search(asked)
    assert steps["culprit"] == {"id": culprit, "sha": shas[culprit], "carried": []}, steps
    assert len(asked) <= 4 and len(set(asked)) == len(asked) and set(asked) <= set(shas.values())
    assert [probe["sha"] for probe in steps["probes"]] == asked and steps["searches"] == 1 and steps["probe_at"] is None
    log = wave.log()
    assert re.fullmatch(rf"- \d{{4}}-\d\d-\d\d \d\d:\d\d integration wave 1: culprit {culprit} {shas[culprit]}", log[-1]), log[-1]
    probe_lines = [line for line in log if " probe " in line]
    assert len(probe_lines) == len(asked)
    for line, sha in zip(probe_lines, asked):
        owner = next(sid for sid, merged in shas.items() if merged == sha)
        assert re.search(rf"integration wave 1: probe {owner} {sha} (passed|failed)$", line), line


@needs_git
def test_search_wave_of_one_needs_no_probe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wave = Wave(tmp_path, monkeypatch, ("s1",), planted=("s1",))
    only = wave.merge("s1")
    out, code = wave.run_at(only, "tip-run.txt")
    tip = _payload(wave.tip(out, code))  # through the command
    assert tip["culprit"] == {"id": "s1", "sha": only, "carried": []} and tip["probe_at"] is None
    log = wave.log()
    assert log[-2].endswith(f"integration wave 1: tip {only} failed: {_id('s1')}")
    assert log[-1].endswith(f"integration wave 1: culprit s1 {only}"), "the culprit line follows the red tip line"
    steps = wave.cli_steps()
    assert steps["culprit"] == tip["culprit"] and steps["probes"] == [] and steps["searches"] == 1
    assert steps["probe_at"] is None and wave.steps() == steps, "in process and through the command alike"
    before = wave.state().path.read_bytes()
    assert "no search is open" in _refused(wave.probe(only, out, code))
    assert _refusal(wave.probe_now, only, out, code).startswith("integrate probe: no search is open")
    assert wave.state().path.read_bytes() == before


@needs_git
def test_search_resumes_after_an_interruption(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ids = tuple(f"s{n}" for n in range(1, 8))
    wave = Wave(tmp_path, monkeypatch, ids, planted=("s5",))
    shas = wave.merge_many()
    wave.red_tip()
    asked: list[str] = []
    for stopped in (1, 2):
        wave.drive_search(asked, stop_after=1, checkout=True)
        assert len(asked) == stopped
        # a fresh read of the Log, in this process and through the command, names the same next probe
        view = rs.integration_search(wave.state(), wave.home, "main")
        assert view is not None and view["probe_at"] is not None
        assert wave.cli_steps()["probe_at"] == view["probe_at"] == wave.steps()["probe_at"]
        assert view["probe_at"]["sha"] not in asked
        assert [probe["sha"] for probe in wave.steps()["probes"]] == asked, "the probes come back from the Log"
    steps = wave.drive_search(asked)
    assert steps["culprit"] == {"id": "s5", "sha": shas["s5"], "carried": []}
    assert len(asked) == 3 and len(set(asked)) == 3, asked


@needs_git
def test_search_bounded_below_by_a_resolved_merge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ids = tuple(f"s{n}" for n in range(1, 7))
    wave = Wave(tmp_path, monkeypatch, ids, planted=("s5",))
    shas = wave.merge_many()
    for text in (
        "integration wave 1: started",
        f"integration wave 1: checks s4 passed at {shas['s4']}",  # before the resolution: no bound
        "integration wave 1: conflict on s4: integrator started",
        "integration wave 1: checks s4 passed",  # after a resolution, but with no sha: history, never a bound
        "integration wave 1: merged s2 through the cut of s3",
        f"integration wave 1: checks s2 passed at {shas['s2']}",  # after a cut's resolution: a bound
        "integration wave 1: conflict on s3: integrator started",
        f"integration wave 1: checks s3 passed at {shas['s3']}",  # the highest bound
        "integration wave 1: merged s5",
        f"integration wave 1: checks s5 passed at {shas['s5']}",  # a plain per-merge line: history, never a bound
        "integration wave 1: conflict on s4: integrator started",  # a failed run does not end a resolution:
        f"integration wave 1: checks s4 failed at {shas['s5']}",
        f"integration wave 1: checks s4 passed at {shas['s4']}",  # the integrator's fix, then a green run: a bound
    ):
        wave.log_line(text)
    wave.red_tip()
    asked: list[str] = []
    steps = wave.drive_search(asked)
    assert steps["culprit"] == {"id": "s5", "sha": shas["s5"], "carried": []}
    assert asked == [shas["s5"]], "nothing at or below s4 is probed: the green run after the failed one is the bound"
    # a bound is a commit, not a slice id: s2 merged again after its first merge was resolved and checked green
    # (A: a conflict; A3: the cut's tip merged `--via` s3, then s2 again for what it gained since the cut)
    for name, cut in (("again", False), ("cut", True)):
        again, merges = _resolved_then_merged_again(tmp_path / name, monkeypatch, cut)
        tip = again.red_tip()
        assert tip["ids"] == [_id("s2")]
        merged = rs.integration_search(again.state(), again.home, "main")["candidates"]  # type: ignore[index]
        assert [c["sha"] for c in merged].count(merges["second"]) == 1
        asked = []
        found = again.drive_search(asked)["culprit"]
        assert found is not None and found["sha"] == merges["second"] and found["id"] == "s2", (name, found)
        assert merges["first"] not in asked and len(asked) <= math.ceil(math.log2(len(merged))), (name, asked)
    # the line the command line writes carries the integration branch's head; a branch that is not there leaves it out
    head = again.head()
    done = _payload(run_cli(again.home, "integrate", "step", "1", "checks-failed", "s3"))
    assert done["log"] == f"integration wave 1: checks s3 failed at {head}", done
    done = _payload(run_cli(again.home, "integrate", "step", "1", "checks-passed", "s2"))
    assert done["log"] == f"integration wave 1: checks s2 passed at {head}" and again.log()[-1].endswith(done["log"])
    assert [s["kind"] for s in again.steps()["steps"]][-2:] == ["checks-failed", "checks-passed"], "no sha key in a step"
    assert "sha" not in again.steps()["steps"][-1]
    assert rs.integrate_step(again.state(), "1", "checks-passed", "s1")["log"] == "integration wave 1: checks s1 passed"
    for kind, bad in (("checks-passed", "abc"), ("merged", head)):
        with pytest.raises(rs.RoadmapError, match="full id"):
            rs.integrate_step(again.state(), "1", kind, "s1", sha=bad)
    _git(again.home, "update-ref", "-d", f"refs/heads/{again.branch}")
    assert _payload(run_cli(again.home, "integrate", "step", "1", "checks-passed", "s1"))["log"] == (
        "integration wave 1: checks s1 passed"
    )


@needs_git
def test_search_names_a_slice_with_no_merge_of_its_own(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wave = Wave(tmp_path, monkeypatch)  # s1, s2, s3
    wave.plant("s1")
    _git(wave.scratch("s2"), "merge", "-q", "--no-edit", "feature/s1")  # s2 was cut from s1: it holds s1
    wave.merge("s2")
    wave.merge("s3")  # s1 is never merged on its own
    second = _git(wave.worktree, "rev-parse", "HEAD~1")
    wave.red_tip()
    steps = wave.drive_search()
    assert steps["culprit"] == {"id": "s2", "sha": second, "carried": ["s1"]}, steps["culprit"]
    assert wave.log()[-1].endswith(f"integration wave 1: culprit s2 {second}"), "the Log line names the merge only"


@needs_git
def test_search_matches_a_merge_to_its_slice_by_head_then_base_sha(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wave = Wave(tmp_path, monkeypatch, ("sa", "sb", "sc"))
    cut = tmp_path / "cut"
    _git(wave.home, "worktree", "add", "-q", str(cut), "-b", "cut", "origin/main")
    (cut / "cut.txt").write_text("cut\n", encoding="utf-8")
    _git(cut, "add", "cut.txt")
    _git(cut, "commit", "-q", "-m", "the cut")
    x = _git(cut, "rev-parse", "HEAD")
    _git(wave.scratch("sc"), "merge", "-q", "--no-edit", "cut")
    _git(wave.scratch("sb"), "merge", "-q", "--no-edit", "cut")
    _git(wave.scratch("sb"), "merge", "-q", "--no-edit", "feature/sc")  # sb holds sc's head and the cut
    state = wave.state()
    rs.slice_row(state, "sc")["base-sha"] = x  # the cut that carried it
    rs.save_state(state)
    _git(wave.worktree, "merge", "-q", "--no-ff", "cut", "-m", "merge the cut")
    for sid in ("sa", "sc", "sb"):
        wave.merge(sid)
    found = rs._slice_merges(wave.state(), wave.home, "origin/main", wave.head())
    # the cut: no head is it, so the base-sha names sc (not sb, the earlier slice that holds it); sc's own merge: its
    # head names sc (not sb, which holds that head and has no merge yet)
    assert [merge["id"] for merge in found] == ["sc", "sa", "sc", "sb"]
    state = wave.state()
    rs.slice_row(state, "sc")["base-sha"] = ""
    rs.save_state(state)
    again = rs._slice_merges(wave.state(), wave.home, "origin/main", wave.head())
    assert [merge["id"] for merge in again] == ["sb", "sa", "sc", "sb"], "without a base-sha: the earliest slice with no merge yet"


@needs_git
@pytest.mark.parametrize("tip_ids, probe_ids, probe_code, red", [
    (LONG_NAMES, (LONG_NAMES[-1],), 1, True),  # 60 ids: the one the tip line cut is still the tip's
    (LONG_NAMES, (LONG_NAMES[0],), 1, True),
    (LONG_NAMES, ("t_other",), 1, False),
    ((HUGE_NAME,), (HUGE_NAME,), 1, True),  # one id over a line's 300 characters
    ((HUGE_NAME,), (), 2, False),  # a run with no id is green for a tip that has one
    ((HUGE_NAME,), ("t_other",), 1, False),
    (("t_a",), ("t_other",), 1, False),
    (("t_a",), ("t_other", "t_a"), 1, True),
    (("t_a",), ("t_a",), 0, True),
    (("t_a",), (), 0, False),
    (("t_a",), (), 1, False),
    ((), (), 2, True),
    ((), ("t_x",), 1, False),
    ((), (), 0, False),
])
def test_probe_red_only_on_a_tip_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tip_ids: tuple[str, ...], probe_ids: tuple[str, ...],
    probe_code: int, red: bool,
) -> None:
    wave = Wave(tmp_path, monkeypatch, ("s1", "s2"))
    first = wave.merge("s1")
    wave.merge("s2")
    if tip_ids:
        wave.tip_now(wave.run_output(*[f"tests/t.py::{item}" for item in tip_ids]), 1)
    else:
        noid = wave.tmp / "noid.txt"
        noid.write_text("Traceback (most recent call last):\nImportError: no module named x\n", encoding="utf-8")
        wave.tip_now(noid, 2)
    assert wave.steps()["probe_at"] == {"id": "s1", "sha": first}
    if tip_ids:
        line = wave.log()[-1]
        assert "(no id)" not in line and (len(line) < 600 or "more)" in line), line
        assert wave.steps()["tip"]["ids"] == [f"tests/t.py::{item}" for item in tip_ids], "the whole list, none cut"
        assert wave.state().sections["Tip failures"].count("\n") == len(tip_ids) - 1
    out = wave.run_output(*[f"tests/t.py::{item}" for item in probe_ids], name="probe.txt")
    result = wave.probe_now(first, out, probe_code)
    assert result["verdict"] == ("failed" if red else "passed"), result
    assert result["culprit"]["id"] == ("s1" if red else "s2") and result["probe_at"] is None
    assert re.search(rf"probe s1 {first} {'failed' if red else 'passed'}$", wave.log()[-2]), wave.log()[-3:]


@needs_git
def test_probe_refused_at_another_commit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ids = tuple(f"s{n}" for n in range(1, 6))
    wave = Wave(tmp_path, monkeypatch, ids, planted=("s4",))
    shas = wave.merge_many()
    wave.red_tip()
    due = wave.steps()["probe_at"]["sha"]
    out, code = wave.run_at(due, "probe.txt")
    path = wave.state().path
    before = path.read_bytes()
    others = [sha for sha in shas.values() if sha != due]
    for wrong in (others[0], shas["s5"], due[:10], due[:39], due.upper(), "", "HEAD"):
        message = _refusal(wave.probe_now, wrong, out, code)
        assert due in message and "nothing was recorded" in message, message
        assert path.read_bytes() == before, f"{wrong!r} wrote something"
    dead = wave.tmp / "dead.txt"
    dead.write_text("run.sh: line 3: pytest: command not found\n", encoding="utf-8")
    assert "could not start" in _refusal(wave.probe_now, due, dead, 127)
    assert path.read_bytes() == before
    assert "nothing was recorded" in _refused(wave.probe(due[:10], out, code)), "and through the command"
    assert path.read_bytes() == before
    state = wave.state()
    state.header["merge-policy"] = "per-slice"
    rs.save_state(state)
    before = path.read_bytes()
    assert "nothing to integrate" in _refusal(wave.probe_now, due, out, code)
    assert path.read_bytes() == before
    state.header["merge-policy"] = "integrate"
    rs.save_state(state)
    assert "goes with integrate probe" in _refused(run_cli(wave.home, "integrate", "steps", "--at", due))
    assert "needs --at" in _refused(run_cli(wave.home, "integrate", "probe", "--from", str(out)))
    assert _payload(wave.probe(due, out, code))["sha"] == due, "the asked commit is accepted"
    # a tip line marked cut whose sha has no list in the state file (a hand edit): the probe is refused, nothing written
    (tmp_path / "cut").mkdir()
    cut = Wave(tmp_path / "cut", monkeypatch, ("s1", "s2"))
    first = cut.merge("s1")
    cut.merge("s2")
    cut.tip_now(cut.run_output(*[f"tests/t.py::{item}" for item in LONG_NAMES]), 1)
    assert cut.steps()["probe_at"] == {"id": "s1", "sha": first} and "more)" in cut.log()[-1]
    assert _next(cut) == "probe", "with its list the cut tip is probed"
    _without_tip_failures(cut)
    assert _next(cut) == "blocked", "no list, no probe can be judged: the wave is blocked, not sent to a probe"
    shown = cut.run_output(f"tests/t.py::{LONG_NAMES[-1]}", name="probe.txt")
    before = cut.state().path.read_bytes()
    message = _refusal(cut.probe_now, first, shown, 1)
    assert "cut" in message and "nothing was recorded" in message and "Tip failures" in message, message
    assert cut.state().path.read_bytes() == before
    assert "nothing was recorded" in _refused(cut.probe(first, shown, 1)), "and through the command"
    assert cut.state().path.read_bytes() == before


@needs_git
@pytest.mark.parametrize("case", ["green-at-the-last-merge", "red-at-the-last-merge", "fix-before-the-first-run"])
def test_search_after_a_fix_names_the_fix_commits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    wave = Wave(tmp_path, monkeypatch, planted=("s2",))  # s1, s2, s3
    shas = wave.merge_many()
    earlier = case != "fix-before-the-first-run"
    if earlier:
        assert wave.tip_now(wave.run_output("tests/t.py::t_old"), 1)["verdict"] == "failed"
    if case == "red-at-the-last-merge":
        _git(wave.worktree, "commit", "-q", "--allow-empty", "-m", "fix one")
        _git(wave.worktree, "commit", "-q", "--allow-empty", "-m", "fix two")
    else:  # the fix removes s2's failure and brings a new one
        _git(wave.worktree, "rm", "-q", "bad-s2.txt")
        (wave.worktree / "bad-fix.txt").write_text("bad\n", encoding="utf-8")
        _git(wave.worktree, "add", "bad-fix.txt")
        _git(wave.worktree, "commit", "-q", "-m", "fix one")
        _git(wave.worktree, "commit", "-q", "--allow-empty", "-m", "fix two")
    fixed = wave.head()
    assert fixed != shas["s3"]
    tip = wave.red_tip()
    assert tip["verdict"] == "failed" and tip["ids"] == [_id("s2" if case == "red-at-the-last-merge" else "fix")]
    assert tip["probe_at"] == {"id": "s3", "sha": shas["s3"]}, "the first probe is the last merge"
    assert wave.steps()["searches"] == (2 if earlier else 1) and wave.steps()["probes"] == []
    asked: list[str] = []
    steps = wave.drive_search(asked)
    if case == "red-at-the-last-merge":
        assert steps["culprit"] == {"id": "s2", "sha": shas["s2"], "carried": []}
        assert asked[0] == shas["s3"] and len(asked) <= 3
    else:
        assert asked == [shas["s3"]], "green at the last merge: no other probe"
        assert steps["culprit"] == {"fix_commits": True, "sha": fixed}
        assert wave.log()[-1].endswith(f"integration wave 1: culprit fix commits {fixed}")
        assert wave.log()[-2].endswith(f"integration wave 1: probe s3 {shas['s3']} passed")


@needs_git
def test_search_a_tip_sharing_an_id_starts_no_search(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wave = Wave(tmp_path, monkeypatch, planted=("s2",))
    shas = wave.merge_many()
    wave.red_tip()
    named = wave.drive_search()["culprit"]
    assert named is not None and named["id"] == "s2"
    out, code = wave.run_at(shas["s2"], "late.txt")
    again = wave.red_tip()  # the same ids: back to the integrator, no search
    assert again["probe_at"] is None and again["culprit"] == named
    steps = wave.steps()
    assert steps["searches"] == 1 and steps["probe_at"] is None and steps["culprit"] == named
    before = wave.state().path.read_bytes()
    assert "no search is open" in _refusal(wave.probe_now, shas["s2"], out, code)
    assert wave.state().path.read_bytes() == before
    noid = wave.tmp / "noid.txt"
    noid.write_text("Traceback (most recent call last):\nImportError: no module named x\n", encoding="utf-8")
    third = wave.tip_now(noid, 2)  # no id shares none with the last red tip: a second search
    assert third["probe_at"] is not None and third["culprit"] is None and wave.steps()["searches"] == 2
    fourth = wave.tip_now(noid, 2)  # two `(no id)` tips share
    assert fourth["probe_at"] is None and wave.steps()["searches"] == 2 and wave.steps()["probes"] == []
    # the shared id is the 60th, beyond what the first tip's line could hold: still shared, so no new search
    (tmp_path / "far").mkdir()
    far = Wave(tmp_path / "far", monkeypatch, ("s1", "s2"))
    far.merge("s1")
    far.merge("s2")
    far.tip_now(far.run_output(*[f"tests/t.py::{item}" for item in LONG_NAMES]), 1)
    assert far.steps()["searches"] == 1 and far.steps()["probe_at"] is not None
    far.commit_empty("fix one")
    again = far.tip_now(far.run_output(f"tests/t.py::{LONG_NAMES[-1]}", "tests/t.py::t_new", name="again.txt"), 1)
    assert again["verdict"] == "failed" and again["probe_at"] is None
    assert far.steps()["searches"] == 1 and far.steps()["probes"] == [], "it shares the 60th id: no new search"
    far.commit_empty("fix two")
    far.tip_now(far.run_output("tests/t.py::t_third", name="other.txt"), 1)  # shares none with the last red tip
    assert far.steps()["searches"] == 2


@needs_git
def test_search_a_merge_of_the_trunk_is_no_candidate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wave = Wave(tmp_path, monkeypatch, ("sa", "sb"))
    (wave.home / "newer.txt").write_text("newer\n", encoding="utf-8")  # the trunk moves on
    _git(wave.home, "add", "newer.txt")
    _git(wave.home, "commit", "-q", "-m", "trunk moves")
    _git(wave.home, "push", "-q", "origin", "main")
    _git(wave.scratch("sb"), "merge", "-q", "--no-edit", "origin/main")  # sb was cut from the newer trunk: it holds it
    first = wave.merge("sa")
    _git(wave.worktree, "merge", "-q", "--no-ff", "origin/main", "-m", "merge the trunk")
    last = wave.merge("sb")
    found = rs._slice_merges(wave.state(), wave.home, "origin/main", wave.head())
    assert found == [{"sha": first, "id": "sa", "carried": []}, {"sha": last, "id": "sb", "carried": []}], found


# --------------------------------------------------------------------------
# the fix round and the record: `next`, `fixes`, `detached`, `integrate problem` (step 6, slice 2, task 8)
# --------------------------------------------------------------------------


def _next(wave: Wave) -> str | None:
    return wave.steps()["next"]


@needs_git
def test_steps_next_at_each_stage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wave = Wave(tmp_path, monkeypatch, planted=("s2",))  # s1, s2, s3
    view = wave.steps()
    assert view["next"] == "merge" and view["fixes"] == 0 and view["detached"] is False and view["steps"] == []
    wave.merge("s1")
    assert _next(wave) == "merge"
    wave.step("conflict", "s1")  # a resolved merge without its run comes before the merges still to do
    assert wave.steps()["needs_checks"] == ["s1"] and _next(wave) == "checks"
    wave.step("checks-passed", "s1")
    assert _next(wave) == "merge"
    wave.merge_many(("s2", "s3"))
    wave.round_start(1)  # the integrator that resolved a conflict before any tip run is no fix round
    wave.round_end(1, "done")
    assert _next(wave) == "tip", "a clean merge needs no run of its own"
    wave.red_tip()
    assert _next(wave) == "probe" and wave.steps()["fixes"] == 0
    wave.drive_search()
    assert _next(wave) == "integrator", "the culprit is named"
    wave.round_start(2)
    assert _next(wave) == "integrator" and wave.steps()["fixes"] == 1, "a round is open"
    wave.round_end(2, "done")
    assert _next(wave) == "tip", "a fix needs a new run, even when it changed nothing"
    wave.commit_empty("fix")
    wave.tip_now(wave.run_output(), 0)
    assert _next(wave) == "land"
    wave.step("opened", pr=4)
    assert _next(wave) == "land"
    wave.step("closed")
    assert _next(wave) is None
    wave.round_start(3)
    wave.round_end(3, "blocked")
    assert _next(wave) == "blocked", "a blocked integrator ends the wave, closed or not"
    state = wave.state()
    state.header["merge-policy"] = "per-slice"
    rs.save_state(state)
    again = wave.steps()
    assert again["next"] is None and again["detached"] is False and again["probe_at"] is None


@needs_git
def test_next_is_land_only_after_a_green_tip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wave = Wave(tmp_path, monkeypatch)
    wave.merge_many()
    assert _next(wave) == "tip"
    assert wave.tip_now(wave.run_output(_id("x")), 1)["verdict"] == "failed"
    assert _next(wave) == "probe", "a red tip never lands"
    wave.drive_search()
    assert _next(wave) == "integrator"
    assert wave.tip_now(wave.run_output(), 0)["verdict"] == "passed"
    assert _next(wave) == "land"
    wave.commit_empty("a fix after the green run")
    assert _next(wave) == "tip", "a commit after the green run needs a new run"
    wave.round_start(1)
    assert _next(wave) == "integrator", "an open round comes before the run it will need"
    wave.round_end(1, "done")
    assert _next(wave) == "tip"
    wave.tip_now(wave.run_output(), 0)
    assert _next(wave) == "land"
    wave.round_start(2)
    wave.round_end(2, "done")
    assert _next(wave) == "tip", "a round that ended done after the run, with no new commit, needs a new run"
    wave.tip_now(wave.run_output(), 0)
    assert _next(wave) == "land" and wave.steps()["tip"]["sha"] == wave.head()
    wave.step("opened", pr=9)  # the integration branch is checked out detached for a probe: the head is the ref's
    _git(wave.worktree, "checkout", "-q", "--detach", wave.sha["s1"])
    view = wave.steps()
    assert view["next"] == "land" and view["detached"] is True


@needs_git
def test_same_ids_red_again_go_back_once_then_block(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wave = Wave(tmp_path, monkeypatch, planted=("s2",))
    wave.merge_many()
    assert wave.red_tip()["ids"] == [_id("s2")]
    assert wave.drive_search()["culprit"]["id"] == "s2"
    wave.round_start(1)
    wave.round_end(1, "done")
    wave.commit_empty("fix one")
    again = wave.red_tip()
    assert again["ids"] == [_id("s2")] and again["probe_at"] is None
    view = wave.steps()
    assert view["next"] == "integrator" and view["searches"] == 1 and view["fixes"] == 1, "back to the integrator, once"
    wave.round_start(2)
    assert _next(wave) == "integrator", "the second round is running: not blocked yet"
    wave.round_end(2, "done")
    assert _next(wave) == "tip"
    wave.commit_empty("fix two")
    wave.red_tip()
    view = wave.steps()
    assert view["next"] == "blocked" and view["searches"] == 1 and view["fixes"] == 2
    assert "no search is open" in _refusal(wave.probe_now, wave.head(), wave.run_output(_id("s2")), 1)
    # other ids start a new search instead: the same-ids count begins again
    other = wave.tip_now(wave.run_output(_id("other")), 1)
    assert other["probe_at"] is not None and _next(wave) == "probe"
    # ids the first tip line cut: a done round with no new commit, then a subset red at the same sha, goes back once
    (tmp_path / "cut").mkdir()
    cut = Wave(tmp_path / "cut", monkeypatch, ("s1", "s2", "s3"))
    cut.merge_many()
    first = [f"tests/t.py::{name}" for name in LONG_NAMES]
    cut.tip_now(cut.run_output(*first), 1)
    cut.drive_search()
    cut.round_start(1)
    cut.round_end(1, "done")
    assert _next(cut) == "tip"
    again = cut.tip_now(cut.run_output(*first[10:], name="again.txt"), 1)  # 50 of the 60, no new id
    view = cut.steps()
    assert view["searches"] == 1 and view["next"] == "integrator" and again["probe_at"] is None, "the cut line's whole list"
    cut.round_start(2)
    cut.round_end(2, "done")
    assert _next(cut) == "tip"
    cut.tip_now(cut.run_output(*first[20:], name="third.txt"), 1)
    view = cut.steps()
    assert view["searches"] == 1 and view["next"] == "blocked"


@needs_git
def test_third_search_blocks_the_wave(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wave = Wave(tmp_path, monkeypatch)
    shas = wave.merge_many()
    for name in ("a", "b"):
        assert wave.tip_now(wave.run_output(_id(name)), 1)["probe_at"] is not None
    assert _next(wave) == "probe" and wave.steps()["searches"] == 2
    third = wave.tip_now(wave.run_output(_id("c")), 1)
    assert third["probe_at"] is None and third["culprit"] is None
    view = wave.steps()
    assert view["next"] == "blocked" and view["searches"] == 3 and view["probe_at"] is None
    assert not any("culprit" in line for line in wave.log()), "no culprit line for a blocked third search"
    assert "no search is open" in _refusal(wave.probe_now, shas["s3"], wave.run_output(_id("c")), 1)
    assert wave.steps()["probes"] == []


@needs_git
@pytest.mark.parametrize("case", ["merge", "fix-commits", "shared-ids", "sixty-long-ids"])
def test_integrate_problem_lists_every_probe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    ids = ("s1", "s2", "s3") if case == "fix-commits" else ("s1", "s2", "s3", "s4")
    wave = Wave(tmp_path, monkeypatch, ids, planted=() if case in ("fix-commits", "sixty-long-ids") else ("s3",))
    shas = wave.merge_many()
    target = tmp_path / "out" / "deeper" / "problem.md"
    assert "not red" in _refusal(rs.integrate_problem, wave.state(), wave.home, "main", target)
    assert not target.parent.exists(), "a refusal writes nothing"
    if case == "fix-commits":
        (wave.worktree / "bad-fix.txt").write_text("bad\n", encoding="utf-8")
        _git(wave.worktree, "add", "bad-fix.txt")
        _git(wave.worktree, "commit", "-q", "-m", "fix one")
    many = [f"tests/t.py::{item}" for item in LONG_NAMES]
    if case == "sixty-long-ids":  # every probe is green: the culprit is the last merge, the tip's ids are many and long
        tip = wave.tip_now(wave.run_output(*many), 1)
        assert tip["ids"] == many and "(+" in wave.log()[-1] and wave.log()[-1].endswith(" more)")
    else:
        tip = wave.red_tip()
    steps = wave.drive_search()
    culprit = steps["culprit"]
    assert culprit is not None and steps["probes"]
    if case == "shared-ids":
        wave.commit_empty("fix two")
        tip = wave.red_tip()
    done = run_cli(wave.home, "integrate", "problem", "--to", str(target))
    result = _payload(done)
    text = target.read_text(encoding="utf-8")
    assert result["probes"] == steps["probes"] and result["culprit"] == culprit and result["to"] == target.as_posix()
    assert tip["sha"] in text and f"`{tip['ids'][0]}`" in text
    for probe in steps["probes"]:
        assert f"`{probe['id']}` `{probe['sha']}` {probe['verdict']}" in text, probe
    assert "the integrator says so in its report" in text and "not the cause" in text
    if case == "fix-commits":
        assert culprit == {"fix_commits": True, "sha": tip["sha"]}
        assert f"`{shas['s3']}..{tip['sha']}`" in text and f"{tip['sha']} fix one" in text
    elif case == "sixty-long-ids":
        assert culprit["id"] == "s4" and f"`s4`, commit `{shas['s4']}`" in text
        assert all(f"`{item}`" in text for item in many), "every failing id, the ones the tip line cut too"
        assert "incomplete" not in text
    else:
        assert culprit["id"] == "s3" and f"`s3`, commit `{shas['s3']}`" in text
    assert ("shares a failing id" in text) == (case == "shared-ids")
    fed = run_cli(wave.home, "kickoff", "integrator", "--problem-from", str(target))
    assert fed.returncode == 0, fed.stdout + fed.stderr
    assert "the integrator says so in its report" in json.loads(fed.stdout).get("text", fed.stdout)
    if case == "sixty-long-ids":  # no length cap: all 60 ids reach the integrator's kickoff
        assert all(item in fed.stdout.replace("\\n", "\n") for item in many), "a kickoff with every id"
        _without_tip_failures(wave)  # the list is gone from the state file: the problem file says it is incomplete
        partial = tmp_path / "partial.md"
        _payload(run_cli(wave.home, "integrate", "problem", "--to", str(partial)))
        assert "incomplete" in partial.read_text(encoding="utf-8")
    state = wave.state()
    state.header["merge-policy"] = "per-slice"
    rs.save_state(state)
    assert "nothing to integrate" in _refusal(rs.integrate_problem, wave.state(), wave.home, "main", target)


@needs_git
def test_steps_flags_a_detached_worktree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wave = Wave(tmp_path, monkeypatch)
    wave.merge("s1")
    assert wave.steps()["detached"] is False and wave.cli_steps()["detached"] is False
    _git(wave.worktree, "checkout", "-q", "--detach", wave.sha["s2"])
    assert wave.steps()["detached"] is True and wave.cli_steps()["detached"] is True
    _git(wave.worktree, "checkout", "-q", wave.branch)
    assert wave.steps()["detached"] is False
    _git(wave.worktree, "checkout", "-q", "--detach")
    _git(wave.home, "worktree", "remove", "--force", str(wave.worktree))
    assert wave.steps()["detached"] is False, "no worktree: nothing is detached"


@needs_git
@pytest.mark.parametrize("format", ["released-85d72e6", "step-4-per-merge-lines"])
def test_old_mid_integration_state_files_resume(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, format: str) -> None:
    wave = Wave(tmp_path, monkeypatch)  # s1, s2, s3
    wave.merge_many(("s1", "s2"))
    if format == "released-85d72e6":
        # the released orchestrator wrote no step line: only free text through `log`, which no reader parses
        for text in (
            "wave 1 integration worktree created at feature/integrate-demo",
            "wave 1: merged s1 into feature/integrate-demo, checks green",
            "wave 1: merged s2 into feature/integrate-demo, checks green",
        ):
            wave.log_line(text)
        assert wave.steps()["steps"] == [], "none of those lines is a step"
    else:
        wave.step("started")
        for sid in ("s1", "s2"):
            wave.step("merging", sid)
            wave.step("merged", sid)
            wave.step("checks-passed", sid)
        assert [step["kind"] for step in wave.steps()["steps"]][:4] == ["started", "merging", "merged", "checks-passed"]
    view = wave.steps()
    assert view["next"] == "merge" and view["needs_checks"] == [] and view["blocked"] is False
    assert wave.cli_steps()["next"] == "merge"
    wave.merge("s3")
    if format != "released-85d72e6":
        for kind in ("merging", "merged"):  # stopped before the run this merge used to need
            wave.step(kind, "s3")
    assert _next(wave) == "tip" and wave.steps()["needs_checks"] == []
    wave.tip_now(wave.run_output(), 0)
    assert _next(wave) == "land"


# --------------------------------------------------------------------------
# the baseline, reused (`baseline reuse`)
# --------------------------------------------------------------------------

REUSE_IDS = ("tests/t.py::t_a", "tests/t.py::t_b")


def _landed_wave(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, landed: Any = True, tip: str = "green",
) -> tuple[Wave, str]:
    """Wave 1's integration, then wave 2's header: the baseline held `REUSE_IDS`, the merges ran green (those ids
    known), the integration branch merged into home's trunk (and pushed), and bookkeeping, spec and plan files
    committed on top. `landed` is True, False (the branch stays out of the trunk) or `unlogged` (merged, no landed line). `tip` is `green`, `green-then-red` (a red tip line after the green one) or `red`."""
    wave = Wave(tmp_path, monkeypatch)
    wave.baseline(*REUSE_IDS)
    wave.step("started")
    sha = wave.merge_all()
    if tip != "red":
        assert _payload(wave.tip(wave.run_output(*REUSE_IDS), 1))["verdict"] == "passed"
    if tip != "green":
        wave.log_line(f"integration wave 1: tip {sha} failed: tests/t.py::t_new")
    if landed:
        _git(wave.home, "merge", "-q", "--no-ff", wave.branch, "-m", "land the integration")
        _git(wave.home, "push", "-q", "origin", "main")
        if landed is True:
            wave.log_line(f"integration PR #7 merged {wave.branch} (wave 1)")
    state = wave.state()
    state.header["wave"] = "2"
    rs.save_state(state)
    for name in ("tasks/lessons.md", "TODOS.md", "AGENT_CHANGELOG.md", "docs/plans/2026-12-02-x.md",
                 "docs/specs/2026-12-02-x-design.md", "docs/wiki/index.md"):
        path = wave.home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("notes\n", encoding="utf-8")
        _git(wave.home, "add", name)
    _git(wave.home, "commit", "-q", "-m", "bookkeeping, specs and plans")
    return wave, sha


def _stripped(lines: list[str]) -> list[str]:
    return [re.sub(r"^- \d{4}-\d\d-\d\d \d\d:\d\d ", "", line) for line in lines]


@needs_git
def test_baseline_reused_after_a_landed_integration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wave, sha = _landed_wave(tmp_path, monkeypatch)
    state_file = wave.state().path
    before = state_file.read_bytes()
    before_log = wave.log()
    result = rs.baseline_reuse(wave.state(), wave.home)
    assert result == {"reused": True, "failures": list(REUSE_IDS), "wave": 2, "from_wave": 1, "sha": sha}
    after = wave.state()
    assert after.header["baseline-failures"] == ", ".join(REUSE_IDS)
    assert _stripped(wave.log()[len(before_log):]) == [
        "baseline: 2 known failures (wave 2)", f"baseline reused from integration wave 1 at {sha}",
    ]
    assert len(sha) == 40
    # what `baseline capture` writes for the same ids: the same header value and the same line
    reused_header, reused_new = after.header["baseline-failures"], _stripped(wave.log()[len(before_log):])[0]
    state_file.write_bytes(before)
    _payload(run_cli(wave.home, "baseline", "capture", "--from", str(wave.runfile()), "--exit", "1"))
    captured = wave.state()
    assert captured.header["baseline-failures"] == reused_header
    assert _stripped(wave.log()[len(before_log):]) == [reused_new]
    # through the command line, from the same state
    state_file.write_bytes(before)
    done = run_cli(wave.home, "baseline", "reuse")
    assert done.returncode == 0, done.stdout + done.stderr
    assert json.loads(done.stdout) == result
    assert wave.state().header["baseline-failures"] == reused_header
    assert wave.log()[-1].endswith(f"baseline reused from integration wave 1 at {sha}")
    # a second call finds the baseline taken
    again = rs.baseline_reuse(wave.state(), wave.home)
    assert again["reused"] is False and "already" in again["reason"]


@needs_git
def test_baseline_reuse_takes_no_other_options_and_keeps_the_others_required(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    wave, _ = _landed_wave(tmp_path, monkeypatch)
    before = wave.state().path.read_bytes()
    for extra in (["--from", str(wave.runfile())], ["--exit", "0"], ["--record"]):
        done = run_cli(wave.home, "baseline", "reuse", *extra)
        assert done.returncode == 1 and "takes no --from" in done.stdout, done.stdout + done.stderr
    assert wave.state().path.read_bytes() == before
    assert run_cli(wave.home, "baseline", "capture").returncode == 2
    assert run_cli(wave.home, "baseline", "compare").returncode == 2


def _code_on_trunk(wave: Wave) -> None:
    (wave.home / "app.py").write_text("x = 1\n", encoding="utf-8")
    _git(wave.home, "add", "app.py")
    _git(wave.home, "commit", "-q", "-m", "code on the trunk")


def _file_gone(wave: Wave) -> None:
    wave.runfile().unlink()


def _per_slice(wave: Wave) -> None:
    state = wave.state()
    state.header["merge-policy"] = "per-slice"
    rs.save_state(state)


def _wave_one(wave: Wave) -> None:
    state = wave.state()
    state.header["wave"] = "1"
    rs.save_state(state)


def _already_captured(wave: Wave) -> None:
    wave.log_line("baseline: 0 known failures (wave 2)")


def _dirty_code(wave: Wave) -> None:
    (wave.home / "scratch.py").write_text("x = 1\n", encoding="utf-8")


def _renamed_code(wave: Wave) -> None:
    """A code file moved into `docs/plans/`: a rename git names by its destination only, a code change all the same."""
    _git(wave.home, "mv", "s1.txt", "docs/plans/s1.txt")
    _git(wave.home, "commit", "-q", "-m", "move code into plans")


def _renamed_uncommitted(wave: Wave) -> None:
    _git(wave.home, "mv", "s1.txt", "docs/plans/s1.txt")


@needs_git
@pytest.mark.parametrize("case, landed, tip, change, words", [
    ("code-on-the-trunk", True, "green", _code_on_trunk, ("code", "app.py")),
    ("output-gone", True, "green", _file_gone, ("gone",)),
    ("per-slice", True, "green", _per_slice, ("not integrate",)),
    ("not-landed", False, "green", None, ("landed",)),
    ("merged-without-a-landed-line", "unlogged", "green", None, ("landed",)),
    ("red-tip-after-green", True, "green-then-red", None, ("failed",)),
    ("red-tip-only", True, "red", None, ("failed",)),
    ("already-captured", True, "green", _already_captured, ("already",)),
    ("wave-one", True, "green", _wave_one, ("no earlier",)),
    ("uncommitted-code", True, "green", _dirty_code, ("uncommitted", "scratch.py")),
    ("code-renamed-into-plans", True, "green", _renamed_code, ("code", "s1.txt")),
    ("code-renamed-into-plans-uncommitted", True, "green", _renamed_uncommitted, ("uncommitted", "s1.txt")),
])
def test_baseline_reuse_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str, landed: bool, tip: str, change: Any, words: tuple[str, ...],
) -> None:
    wave, _ = _landed_wave(tmp_path, monkeypatch, landed=landed, tip=tip)
    if change is not None:
        change(wave)
    state_file = wave.state().path
    before = state_file.read_bytes()
    baseline_lines = [line for line in wave.log() if "baseline" in line]
    result = rs.baseline_reuse(wave.state(), wave.home)
    assert result["reused"] is False and set(result) == {"reused", "reason"}, result
    assert all(word in result["reason"] for word in words), result["reason"]
    assert state_file.read_bytes() == before
    done = run_cli(wave.home, "baseline", "reuse")
    assert done.returncode == 0, done.stdout + done.stderr
    assert json.loads(done.stdout) == result
    assert state_file.read_bytes() == before
    assert [line for line in wave.log() if "baseline" in line] == baseline_lines, "no baseline line was added"


# --------------------------------------------------------------------------
# `built <id>`: a slice counts as built for early planning (step 6, slice 3, task 12)
# --------------------------------------------------------------------------


def _built_lines(state: rs.State) -> list[str]:
    return [line for line in state.sections.get("Log", "").splitlines() if " built " in line]


class BuiltSlice:
    """Slice `api` on a real branch and worktree in a home on the given merge policy, with a faked PR for it
    (`pr_over` overrides its fields; `pr = None` is no PR). `commit()` adds a commit to the worktree."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, policy: str = "integrate") -> None:
        monkeypatch.setenv("ROADMAP_NO_GH", "1")
        monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
        tmp_path.mkdir(parents=True, exist_ok=True)
        self.home = make_repo(tmp_path)
        self.state = make_state(self.home)
        self.state.header["merge-policy"] = policy
        self.base = _git(self.home, "rev-parse", "HEAD")
        self.worktree = tmp_path / "wt-api"
        _git(self.home, "worktree", "add", "-q", str(self.worktree), "-b", "feature/api", self.base)
        rs.apply_set(self.state, "slice", "api", ["branch=feature/api", f"worktree={self.worktree.as_posix()}",
                                                  f"base-sha={self.base}"])
        self.pr_over: dict[str, Any] = {}
        self.pr: dict[str, Any] | None = {}
        monkeypatch.setattr(rs, "fetch_origin", lambda root: True)
        monkeypatch.setattr(rs, "_pr_for_branch", lambda branch, root, use_gh, base_sha: self._pr())
        self.commit()

    def commit(self) -> str:
        _git(self.worktree, "commit", "-q", "--allow-empty", "-m", "more api work")
        self.head = _git(self.worktree, "rev-parse", "HEAD")
        return self.head

    def _pr(self) -> dict[str, Any] | None:
        if self.pr is None:
            return None
        return {"number": 5, "state": "OPEN", "head": "feature/api", "base": "main", "cross_repo": False,
                "url": "https://example.invalid/pull/5", "head_oid": self.head, **self.pr_over}

    def built(self) -> dict[str, Any]:
        return rs.built(self.state, self.home, "api", "main")

    def counts(self) -> bool:
        return rs.slice_built(self.state, self.home, rs.slice_row(self.state, "api"))


@needs_git
def test_built_refuses_an_open_pr_that_fails_pr_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    api = BuiltSlice(tmp_path, monkeypatch)
    for over in ({"base": "dev"}, {"state": "CLOSED"}, {"cross_repo": True}, {"head_oid": "0" * 40}):
        api.pr_over = over
        with pytest.raises(rs.RoadmapError, match="pr-check refuses"):
            api.built()
        assert _built_lines(api.state) == [], over
    api.pr_over, api.pr = {}, None  # no PR at all
    with pytest.raises(rs.RoadmapError, match="pr-check refuses"):
        api.built()
    api.pr = {}
    (api.worktree / "left.txt").write_text("x\n", encoding="utf-8")  # a dirty worktree fails pr-check too
    with pytest.raises(rs.RoadmapError, match="worktree dirty"):
        api.built()
    (api.worktree / "left.txt").unlink()
    assert _built_lines(api.state) == []
    result = api.built()  # the clean, matching PR is the one that is written
    assert result["ok"] is True and result["line"] == f"built api at {api.head}"
    assert _built_lines(api.state)[-1].endswith(f" built api at {api.head}")


@needs_git
def test_built_refuses_an_unpushed_local_commit_and_per_slice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    api = BuiltSlice(tmp_path / "a", monkeypatch)
    pr_head = api.head
    api.commit()  # the local branch moved past the PR's head
    monkeypatch.setattr(rs, "pr_check", lambda *a, **k: {"ok": True, "head_oid": pr_head, "problems": [], "dirty_paths": []})
    with pytest.raises(rs.RoadmapError, match="push it first"):
        api.built()
    assert _built_lines(api.state) == []
    per_slice = BuiltSlice(tmp_path / "b", monkeypatch, policy="per-slice")
    with pytest.raises(rs.RoadmapError, match="only `integrate` uses it"):
        per_slice.built()
    assert _built_lines(per_slice.state) == []


@needs_git
def test_built_needs_the_current_head_and_a_clean_worktree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    api = BuiltSlice(tmp_path, monkeypatch)
    assert not api.counts()  # no built line yet
    api.built()
    assert api.counts()
    stale = api.head
    api.commit()  # the branch moved past the line
    assert not api.counts()
    (api.worktree / "left.txt").write_text("x\n", encoding="utf-8")
    rs.append_log(api.state, f"built api at {api.head}")  # by hand: pr-check would refuse a dirty worktree
    assert not api.counts(), "a dirty worktree is not built, whatever the line says"
    (api.worktree / "left.txt").unlink()
    assert api.counts()
    rs.append_log(api.state, f"built api at {stale}")  # the last strict line wins, not any line that matches
    assert not api.counts()
    rs.append_log(api.state, f"built api at {api.head}")
    assert api.counts()
    # a line that is not the strict one never counts, and never replaces the last strict one
    rs.append_log(api.state, f"built api at {stale[:12]}")
    rs.append_log(api.state, f"built api at {stale} and more")
    rs.append_log(api.state, f"note built api at {stale}")
    assert api.counts() and rs.last_built_oid(api.state, "api") == api.head
    rs.append_log(api.state, f"built other at {stale}")  # another slice's line is not this slice's
    assert rs.last_built_oid(api.state, "api") == api.head
    # its worktree is there and clean: an empty cell or a folder that is gone is not built
    here = api.worktree.as_posix()
    rs.apply_set(api.state, "slice", "api", ["worktree="])
    assert not api.counts()
    rs.apply_set(api.state, "slice", "api", [f"worktree={(api.worktree.parent / 'gone').as_posix()}"])
    assert not api.counts()
    rs.apply_set(api.state, "slice", "api", [f"worktree={here}"])
    assert api.counts()


@needs_git
def test_built_free_text_is_not_a_built_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    api = BuiltSlice(tmp_path, monkeypatch)
    for text in (f"built api at {api.head} and more", f"built api at {api.head[:10]}", f"the built api at {api.head}",
                 f"built api at {api.head.upper()}"):
        rs.append_log(api.state, text)
    assert rs.last_built_oid(api.state, "api") is None and not api.counts()


@needs_git
def test_a_merged_slice_is_built_under_either_policy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for policy in ("per-slice", "integrate"):
        api = BuiltSlice(tmp_path / policy, monkeypatch, policy=policy)
        assert not api.counts()  # unmerged, and no built line
        if policy == "per-slice":
            rs.append_log(api.state, f"built api at {api.head}")
            assert not api.counts()  # per-slice never reads a built line
        _git(api.home, "merge", "-q", "--ff-only", "feature/api")
        _git(api.home, "push", "-q", "origin", "main")
        assert api.counts()


@needs_git
def test_built_command_refuses_and_writes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    api = BuiltSlice(tmp_path, monkeypatch)  # gh is off in the command's own process: pr-check cannot approve a PR
    rs.save_state(api.state)
    path = api.home / rs.STATE_DIR / "demo.md"
    before = path.read_text(encoding="utf-8")
    assert "pr-check refuses" in _refused(run_cli(api.home, "built", "api"))
    assert path.read_text(encoding="utf-8") == before
    api.state.header["merge-policy"] = "per-slice"
    rs.save_state(api.state)
    assert "only `integrate` uses it" in _refused(run_cli(api.home, "built", "api"))


def test_log_refuses_the_built_line() -> None:
    for text in (f"built api at {'a' * 40}", "built api", "  built x at y", "built "):
        with pytest.raises(rs.RoadmapError, match="starts like a line a subcommand owns"):
            rs.check_log_text(text)
    for text in ("builtin tool", "the built line", "building api at once", "built-in"):
        assert rs.check_log_text(text) == text


def test_log_refuses_the_baseline_line() -> None:
    for text in ("baseline: 2 known failures (wave 1)", "baseline: x", "  baseline: "):
        with pytest.raises(rs.RoadmapError, match="starts like a line a subcommand owns"):
            rs.check_log_text(text)
    for text in ("the baseline: x", "baseline was green", "baselines: none"):
        assert rs.check_log_text(text) == text


# --------------------------------------------------------------------------
# `dispatch` names the slices to plan early: `plan_now` (step 6, slice 3, task 13)
# --------------------------------------------------------------------------

LATER = "outsider"  # the Wave helper's slice of wave 2, planned after `s1`


def _early(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, policy: str = "integrate", slices: tuple[str, ...] = ("s1", "s2", "s3"),
    concurrency: int = 2,
) -> Wave:
    """A running roadmap in wave 1 with real slice branches; `outsider` (wave 2) waits on `s1`'s build."""
    wave = Wave(tmp_path, monkeypatch, slices)
    state = wave.state()
    state.header.update({"status": "running", "wave": "1", "merge-policy": policy, "concurrency": str(concurrency)})
    rs.save_state(state)
    return wave


def _now(wave: Wave, overrides: dict[str, str] | None = None) -> dict[str, Any]:
    """`dispatch`'s answer in-process, on the real status; `overrides` replaces some slices' statuses."""
    payload = rs.gather_status(wave.home, None, None, use_gh=False)
    for item in payload["slices"]:
        if item["id"] in (overrides or {}):
            item["status"] = (overrides or {})[item["id"]]
    return rs.next_dispatch(wave.state(), payload, wave.home)


def _build(wave: Wave, sid: str = "s1") -> None:
    """Slice `sid` counts as built: a `built` line under `integrate`, a merge into the trunk under `per-slice`."""
    state = wave.state()
    if state.header["merge-policy"] == "integrate":
        if not rs.slice_row(state, sid)["worktree"]:  # a built slice has its worktree there and clean
            folder = wave.tmp / f"built-{sid}"
            folder.mkdir(exist_ok=True)
            rs.apply_set(state, "slice", sid, [f"worktree={folder.as_posix()}"])
        rs.append_log(state, f"built {sid} at {wave.sha[sid]}")
        rs.save_state(state)
        return
    rs.apply_set(state, "slice", sid, [f"base-sha={_git(wave.home, 'rev-parse', 'origin/main')}"])
    rs.save_state(state)
    _git(wave.home, "merge", "-q", "--ff-only", f"feature/{sid}")
    _git(wave.home, "push", "-q", "origin", "main")


def _edit(wave: Wave, change: Any) -> None:
    state = wave.state()
    change(state)
    rs.save_state(state)


def _agent_line(wave: Wave, name: str, role: str, ended: str | None = None) -> None:
    wave.log_line(f"agent {name} started: role={role} attempt=1")
    if ended:
        wave.log_line(f"agent {name} ended: outcome={ended} attempt=1")


@needs_git
@pytest.mark.parametrize("policy", ["integrate", "per-slice"])
def test_plan_now_lists_a_slice_whose_plan_after_is_built(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, policy: str
) -> None:
    wave = _early(tmp_path, monkeypatch, policy)
    assert _now(wave)["plan_now"] == [], "its plan-after slice is not built yet"
    _build(wave)
    head = _git(wave.home, "rev-parse", "refs/heads/feature/s1")
    assert _now(wave)["plan_now"] == [{"id": LATER, "reads": [{"slice": "s1", "worktree": (wave.tmp / "built-s1").as_posix() if policy == "integrate" else "", "head": head}]}]
    if policy == "integrate":  # a branch that moved past its `built` line is not built any more
        scratch = wave.scratch("s1")
        _git(scratch, "commit", "-q", "--allow-empty", "-m", "s1 moves on")
        assert _now(wave)["plan_now"] == []


def _sit_in(state: rs.State) -> None:
    state.context[LATER] = "Settled: yes.\nSit-in: yes"


def _other_repo(state: rs.State) -> None:
    rs.apply_set(state, "slice", LATER, ["lane=other:oth"])


def _blocked(state: rs.State) -> None:
    rs.apply_set(state, "slice", LATER, ["blocked=needs the second API key"])


def _plan_on_disk(wave: Wave) -> None:
    plans, specs = wave.home / "docs" / "plans", wave.home / "docs" / "specs"
    plans.mkdir(parents=True)
    specs.mkdir(parents=True)
    (plans / f"2026-12-01-{LATER}.md").write_text(HANDOFF.replace("- id: api", f"- id: {LATER}"), encoding="utf-8")
    (specs / f"2026-12-01-{LATER}-design.md").write_text("# design\n", encoding="utf-8")


@needs_git
@pytest.mark.parametrize("case", ["sit-in", "cross-repo", "blocked", "planned", "planner-running", "current-wave"])
def test_plan_now_excludes_sit_in_cross_repo_blocked_planned_and_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    wave = _early(tmp_path, monkeypatch)
    _build(wave)
    assert [e["id"] for e in _now(wave)["plan_now"]] == [LATER], "the control lists it"
    if case == "planner-running":
        _agent_line(wave, f"plan-{LATER}", "planner")
    elif case == "planned":
        _plan_on_disk(wave)
    elif case == "current-wave":  # the header's wave is its own: the normal planners and leads take it
        _edit(wave, lambda state: state.header.update({"wave": "2"}))
    else:
        _edit(wave, {"sit-in": _sit_in, "cross-repo": _other_repo, "blocked": _blocked}[case])
    assert _now(wave)["plan_now"] == []


@needs_git
@pytest.mark.parametrize("case", ["setup", "planning", "tuning", "merged", "slot-pause", "limit-pause", "limit-wait"])
def test_plan_now_empty_while_paused_or_not_running(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    wave = _early(tmp_path, monkeypatch)
    _build(wave)
    assert [e["id"] for e in _now(wave)["plan_now"]] == [LATER], "the control lists it"
    if case == "slot-pause":
        _edit(wave, lambda state: rs.apply_set(state, "slice", "s2", ["blocked=paused: waiting for a lead slot"]))
    elif case == "limit-pause":
        _edit(wave, lambda state: rs.apply_set(
            state, "slice", "s2", ["blocked=paused: usage limit, retry after 2099-01-01T00:00"]))
    elif case == "limit-wait":  # an agent that ended on the usage limit waits for its restart
        _agent_line(wave, "plan-s3", "planner", ended="limit")
    else:
        _edit(wave, lambda state: state.header.update({"status": case}))
    out = _now(wave)
    assert out["plan_now"] == []
    assert out["slots"] == 2 and out["planning"] == []


@needs_git
def test_slot_shared_between_a_lead_and_an_early_planner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # concurrency 2: `s2` is a dispatchable lead and `s4`'s planner runs: leads and planners fill the two slots
    wave = _early(tmp_path / "d", monkeypatch, slices=("s1", "s2", "s3", "s4"))
    _build(wave)
    _agent_line(wave, "plan-s4", "planner")
    out = _now(wave, {"s2": "planned", "s3": "planned"})
    assert [p["id"] for p in out["planning"]] == ["s4"] and out["building"] == []
    assert out["slots"] == 1 and [d["id"] for d in out["dispatch"]] == ["s2"]
    assert out["waiting"]["s3"] == "no free slot", "the running planner is never stopped for a lead"
    assert out["plan_now"] == []
    # one lead and one running planner under concurrency 3 leave a slot, and the early planner takes it
    _edit(wave, lambda state: state.header.update({"concurrency": "3"}))
    out = _now(wave, {"s2": "planned"})
    assert out["slots"] == 2 and [d["id"] for d in out["dispatch"]] == ["s2"]
    assert [e["id"] for e in out["plan_now"]] == [LATER]
    # leads are given the slot first: two dispatchable leads take both, and no early planner starts
    out = _now(wave, {"s2": "planned", "s3": "planned"})
    assert [d["id"] for d in out["dispatch"]] == ["s2", "s3"] and out["plan_now"] == []
    # a planner that has ended holds no slot
    wave.log_line("agent plan-s4 ended: outcome=done attempt=1")
    assert _now(wave)["planning"] == []
    # `relaunch` out of a pause counts the planner too
    (tmp_path / "r").mkdir()
    _relaunch_counts_the_planner(tmp_path / "r", monkeypatch)


def _relaunch_counts_the_planner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    state = rs.load_state(home, None)
    state.header["concurrency"] = "1"
    rs.append_log(state, "agent plan-ui started: role=planner attempt=1")  # ui is triaged: its planner runs
    rs.save_state(state)
    t = datetime(2026, 11, 26, 14, 5)
    _relaunch(home, pause="slot", now=t)
    state_file = home / rs.STATE_DIR / "demo.md"
    written = state_file.read_bytes()
    with pytest.raises(rs.RoadmapError, match=r"stays paused: no lead slot is free \(0 of 1 building, 1 planning\)"):
        _relaunch(home, cause="slot", now=t + timedelta(minutes=61))
    assert state_file.read_bytes() == written
    state = rs.load_state(home, None)
    rs.append_log(state, "agent plan-ui ended: outcome=done attempt=1")  # the planner ends: its slot is free
    rs.save_state(state)
    assert _relaunch(home, cause="slot", now=t + timedelta(minutes=61))["relaunched"] is True
    assert _row(home)["blocked"] == ""


@needs_git
def test_early_planned_slice_waits_for_its_wave(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wave = _early(tmp_path, monkeypatch, "per-slice")
    _build(wave)  # s1 is merged: the planned slice's plan-after is done
    _plan_on_disk(wave)
    plan = f"docs/plans/2026-12-01-{LATER}.md"
    _edit(wave, lambda state: rs.apply_set(state, "slice", LATER, [f"plan={plan}"]))
    _git(wave.home, "add", "docs")
    _git(wave.home, "commit", "-q", "-m", "Plan outsider early")
    _git(wave.home, "push", "-q", "origin", "main")
    out = _now(wave)  # picked up, but its wave is the next one
    assert all(d["id"] != LATER for d in out["dispatch"]) and out["waiting"][LATER] == "later wave"
    assert out["plan_now"] == []
    _edit(wave, lambda state: state.header.update({"wave": "2"}))  # control: the wave comes
    assert LATER in [d["id"] for d in _now(wave)["dispatch"]]


@needs_git
def test_released_state_file_dispatches_as_before(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    here = Path(__file__).resolve().parent
    found = subprocess.run(["git", "cat-file", "-e", "85d72e6^{commit}"], cwd=here, capture_output=True)
    if found.returncode != 0:  # a shallow clone or a release export holds no history
        pytest.skip("commit 85d72e6 is not in this clone")
    # `integrate`, mid wave 1: s1 builds (gh is off, so no PR is seen), `outsider` of wave 2 waits for it, no built line
    wave = _early(tmp_path, monkeypatch)
    worktree = wave.scratch("s1")
    _edit(wave, lambda state: rs.apply_set(state, "slice", "s1", [
        f"worktree={worktree.as_posix()}", "branch=feature/s1", "lead-id=lead-s1",
        f"base-sha={_git(wave.home, 'rev-parse', 'origin/main')}"]))
    released = tmp_path / "released"
    released.mkdir()
    for name in ("roadmap_state.py", "doctor.py", "settings.py", "plugin_paths.py"):
        source = subprocess.run(
            ["git", "show", f"85d72e6:plugins/roadmap/scripts/{name}"], cwd=here,
            capture_output=True, check=True).stdout
        (released / name).write_bytes(source)
    state_file = wave.home / rs.STATE_DIR / "demo.md"
    before = state_file.read_bytes()

    def run(script: Path) -> dict[str, Any]:
        done = subprocess.run([sys.executable, str(script), "dispatch"], cwd=wave.home, capture_output=True,
                              encoding="utf-8")
        assert state_file.read_bytes() == before, "dispatch writes no Log line"
        return _payload(done)

    old, new = run(released / "roadmap_state.py"), run(Path(rs.__file__))
    assert "plan_now" not in old and new["plan_now"] == [] and new["planning"] == []
    assert old["dispatch"] == new["dispatch"] and old["waiting"] == new["waiting"] and old["slots"] == new["slots"]
    assert old["building"] == new["building"] == ["s1"] and LATER in old["waiting"]
    # second leg: an open PR is not a build. `s1` shows `pr-open`, no `built` line: nothing to plan, Log untouched
    pr = {"number": 5, "state": "OPEN", "head": "feature/s1", "base": "main", "cross_repo": False, "url": "u",
          "head_oid": wave.sha["s1"]}
    monkeypatch.setattr(rs, "_pr_for_branch", lambda branch, root, use_gh, base_sha: dict(pr) if branch == "feature/s1" else None)
    payload = rs.gather_status(wave.home, None, None, use_gh=False)
    assert next(i for i in payload["slices"] if i["id"] == "s1")["status"] == "pr-open"
    assert rs.next_dispatch(wave.state(), payload, wave.home)["plan_now"] == []
    assert state_file.read_bytes() == before
    wave.log_line(f"built s1 at {wave.sha['s1']}")  # the strict line at the local head, the worktree clean
    out = rs.next_dispatch(wave.state(), rs.gather_status(wave.home, None, None, use_gh=False), wave.home)
    assert [e["id"] for e in out["plan_now"]] == [LATER]


@needs_git
def test_dispatch_command_carries_plan_now_and_planning(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wave = _early(tmp_path, monkeypatch)
    _build(wave)
    _agent_line(wave, "plan-s3", "planner")
    out = _payload(run_cli(wave.home, "dispatch"))
    assert [p["id"] for p in out["planning"]] == ["s3"] and out["slots"] == 1
    assert [e["id"] for e in out["plan_now"]] == [LATER]
    assert out["plan_now"][0]["reads"][0]["slice"] == "s1"


# --------------------------------------------------------------------------
# `kickoff planner` for a later wave: what it reads, and the line that records it (step 6, slice 3, task 14)
# --------------------------------------------------------------------------

NOTE = "docs/wiki/raw/2026-12-01-s1-note.md"


def _s1_built_with_a_note(wave: Wave) -> Path:
    """`s1` has a worktree on its branch, a base-sha, one raw note it added, and a `built` line at its head."""
    scratch = wave.scratch("s1")
    (scratch / "docs" / "wiki" / "raw").mkdir(parents=True)
    (scratch / NOTE).write_text("note\n", encoding="utf-8")
    _git(scratch, "add", NOTE)
    _git(scratch, "commit", "-q", "-m", "s1 raw note")
    wave.sha["s1"] = _git(wave.home, "rev-parse", "refs/heads/feature/s1")
    _edit(wave, lambda state: rs.apply_set(state, "slice", "s1", [
        f"worktree={scratch.as_posix()}", "branch=feature/s1", f"base-sha={_git(wave.home, 'rev-parse', 'origin/main')}"]))
    _build(wave)
    return scratch


def _planner_text(wave: Wave, day: date | None = None) -> str:
    """The planner kickoff in-process, dated `day` (today by default, as the command line dates it)."""
    return rs.render_kickoff("planner", wave.state(), wave.home, LATER, {}, "main", "", today=day or date.today())


def _planner_texts(wave: Wave, text: str, day: date) -> set[str]:
    """`text` rendered on `day`, and the render of today too when midnight passed since: a command run in
    between dates its kickoff with either day."""
    return {text} if date.today() == day else {text, _planner_text(wave)}


def _early_lines(wave: Wave) -> list[str]:
    return [line for line in wave.log() if " early plan " in line]


@needs_git
def test_planner_kickoff_early_line_and_read_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wave = _early(tmp_path, monkeypatch)
    scratch = _s1_built_with_a_note(wave)
    where = scratch.as_posix()
    day = date.today()
    text = _planner_text(wave, day)
    assert (f"Slice `s1` is built but not on the trunk: its code is read under `{where}` (read only, never write there)."
            f" Its raw notes: {where}/{NOTE}.") in text
    assert "$" not in text.replace("$HOME", "")
    assert wave.log() == wave.log(), "rendering in-process writes nothing"
    assert _early_lines(wave) == []
    # the command writes the line after the render: the trunk's head, then each waited-on slice's head, 40 characters
    prompt = tmp_path / "prompt.md"
    done = _payload(run_cli(wave.home, "kickoff", "planner", LATER, "--prompt-to", str(prompt)))
    assert done["prompt_to"] == prompt.resolve().as_posix()
    trunk = _git(wave.home, "rev-parse", "HEAD")
    assert len(trunk) == 40 and len(wave.sha["s1"]) == 40
    expected = f"early plan {LATER}: trunk {trunk}, s1 {wave.sha['s1']}"
    assert [line.split(" ", 3)[3] for line in _early_lines(wave)] == [expected]
    assert prompt.read_text(encoding="utf-8").rstrip("\n") in _planner_texts(wave, text, day)
    assert rs.early_plan_reads(wave.state(), LATER) == {"trunk": trunk, "reads": {"s1": wave.sha["s1"]}}
    # a restart renders again and writes another line; the last one counts
    scratch_commit = _git(scratch, "commit-tree", "-p", "HEAD", "-m", "more", "HEAD^{tree}")
    _git(scratch, "reset", "-q", "--soft", scratch_commit)
    moved = _git(wave.home, "rev-parse", "refs/heads/feature/s1")
    assert moved != wave.sha["s1"]
    _payload(run_cli(wave.home, "kickoff", "planner", LATER, "--out", str(tmp_path / "again.md")))
    assert len(_early_lines(wave)) == 2
    assert rs.early_plan_reads(wave.state(), LATER) == {"trunk": trunk, "reads": {"s1": moved}}
    # a slice with no raw notes says `none`, and a slice already on the trunk is not named in the kickoff
    _edit(wave, lambda state: rs.apply_set(state, "slice", "s1", ["base-sha=" + moved]))
    assert "Its raw notes: none." in _planner_text(wave)
    _edit(wave, lambda state: state.header.update({"merge-policy": "per-slice"}))
    assert "built but not on the trunk" not in _planner_text(wave), "the read lines are for `integrate` only"
    # merged into the trunk (the git rule): no read line, though the Log line still names its head
    _edit(wave, lambda state: state.header.update({"merge-policy": "integrate"}))
    _edit(wave, lambda state: rs.apply_set(state, "slice", "s1", [f"base-sha={_git(wave.home, 'rev-parse', 'origin/main')}"]))
    assert "built but not on the trunk" in _planner_text(wave)
    _git(wave.home, "merge", "-q", "--ff-only", "feature/s1")
    _git(wave.home, "push", "-q", "origin", "main")
    assert "built but not on the trunk" not in _planner_text(wave)
    assert rs.early_plan_log_line(LATER, rs.early_plan_facts(wave.state(), wave.home, LATER)).endswith(f"s1 {moved}")


@needs_git
def test_kickoff_planner_of_a_later_wave_writes_its_read_line_from_home_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    wave = _early(tmp_path, monkeypatch)
    scratch = _s1_built_with_a_note(wave)
    state_dir = scratch / rs.STATE_DIR  # a slice's worktree holding a copy of the state file is still not home
    state_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy(wave.state().path, state_dir / "demo.md")
    state_file = wave.state().path
    before = state_file.read_bytes()
    out = run_cli(scratch, "kickoff", "planner", LATER, "--out", str(tmp_path / "away.md"))
    assert "not home" in _refused(out)
    assert state_file.read_bytes() == before and not (tmp_path / "away.md").exists()
    assert (state_dir / "demo.md").read_bytes() == before and _early_lines(wave) == []
    # a boundary kickoff stays allowed away from home: it writes no read line
    _edit(wave, lambda state: state.header.update({"wave": "2"}))
    shutil.copy(wave.state().path, state_dir / "demo.md")
    assert _payload(run_cli(scratch, "kickoff", "planner", LATER, "--out", str(tmp_path / "boundary.md")))["kind"] == "planner"
    assert _early_lines(wave) == []


@needs_git
def test_early_plan_line_is_read_strictly_and_log_refuses_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wave = _early(tmp_path, monkeypatch)
    sha = "a" * 40
    for text in (f"early plan {LATER}: trunk {sha}, s1 {sha}", "early plan x", "  early plan "):
        with pytest.raises(rs.RoadmapError, match="starts like a line a subcommand owns"):
            rs.check_log_text(text)
        assert "starts like a line a subcommand owns" in _refused(run_cli(wave.home, "log", text))
    assert rs.check_log_text("the early plan was fine") == "the early plan was fine"
    assert rs.early_plan_reads(wave.state(), LATER) is None
    for bad in (f"early plan {LATER}: trunk {sha}", f"early plan {LATER}: trunk {sha[:39]}, s1 {sha}",
                f"early plan {LATER}: trunk {sha}, s1 {sha[:39]}", f"early plan {LATER}: trunk {sha}, s1 {sha} extra",
                f"early plan other: trunk {sha}, s1 {sha}", f"early plan {LATER}: trunk {sha.upper()}, s1 {sha}"):
        wave.log_line(bad)
    assert rs.early_plan_reads(wave.state(), LATER) is None
    wave.log_line(f"early plan {LATER}: trunk {sha}, s1 {'b' * 40}, s2 {'c' * 40}")
    assert rs.early_plan_reads(wave.state(), LATER) == {"trunk": sha, "reads": {"s1": "b" * 40, "s2": "c" * 40}}


@needs_git
def test_planner_kickoff_at_the_boundary_unchanged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wave = _early(tmp_path, monkeypatch)
    _s1_built_with_a_note(wave)
    _edit(wave, lambda state: state.header.update({"wave": "2"}))  # `outsider` is of wave 2: the boundary
    assert wave.state().header["wave"] == "2"
    day = date.today()
    text = _planner_text(wave, day)
    assert "built but not on the trunk" not in text and "raw notes" not in text
    # the same rendering with the early code taken out, byte for byte
    with monkeypatch.context() as patch:
        patch.setattr(rs, "early_plan_facts", lambda state, root, slice_id: None)
        assert _planner_text(wave, day) == text
    state_file = wave.state().path
    before = state_file.read_bytes()
    done = _payload(run_cli(wave.home, "kickoff", "planner", LATER, "--out", str(tmp_path / "out.md")))
    assert done["text"] in _planner_texts(wave, text, day)
    assert state_file.read_bytes() == before, "no Log line at the boundary"
    # a slice of the current wave (no plan-after) is the same
    rs_state = wave.state()
    assert rs.early_plan_facts(rs_state, wave.home, "s2") is None
    # control: with the header back at wave 1 the same slice is early, and the line appears
    _edit(wave, lambda state: state.header.update({"wave": "1"}))
    assert "built but not on the trunk" in _planner_text(wave)
    _payload(run_cli(wave.home, "kickoff", "planner", LATER, "--out", str(tmp_path / "out.md")))
    assert len(_early_lines(wave)) == 1


# --------------------------------------------------------------------------
# `recheck <id>`: an early plan's re-check, and the guard on dispatch (step 6, slice 3, task 15)
# --------------------------------------------------------------------------

TRUNK_FILES = {"lib/a.py": "a\n", "lib/b.py": "b\n", "app.txt": "app\n", "other/x.txt": "x\n"}


def _write_files(root: Path, files: dict[str, str | None]) -> None:
    for rel, text in files.items():
        path = root / rel
        if text is None:
            path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _trunk_commit(wave: Wave, files: dict[str, str | None]) -> None:
    """One commit on the trunk (home's `main`), pushed: `None` deletes a file."""
    _write_files(wave.home, files)
    for rel in files:
        _git(wave.home, "add", "-A", "--", rel)
    _git(wave.home, "commit", "-q", "-m", "trunk work")
    _git(wave.home, "push", "-q", "origin", "main")


def _plan_owning(wave: Wave, owned: str) -> None:
    plans, specs = wave.home / "docs" / "plans", wave.home / "docs" / "specs"
    plans.mkdir(parents=True, exist_ok=True)
    specs.mkdir(parents=True, exist_ok=True)
    text = HANDOFF.replace("- id: api", f"- id: {LATER}").replace("src/api/**, tests/api/**", owned)
    (plans / f"2026-12-01-{LATER}.md").write_text(text, encoding="utf-8")
    (specs / f"2026-12-01-{LATER}-design.md").write_text("# design\n", encoding="utf-8")


def _read_line(wave: Wave) -> str:
    """The planner reads now: the `early plan` line `kickoff planner` would write, written."""
    line = rs.early_plan_log_line(LATER, rs.early_plan_facts(wave.state(), wave.home, LATER))
    wave.log_line(line)
    return line


def _land_s1(wave: Wave) -> None:
    """`s1` lands on the trunk by a merge commit (its base is the cut `s1` was made from), pushed."""
    _git(wave.home, "merge", "-q", "--no-ff", "-m", "merge s1", "feature/s1")
    _git(wave.home, "push", "-q", "origin", "main")


def _early_planned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, owned: str = "lib/**, app.txt", boundary: bool = True,
) -> Wave:
    """`outsider` (wave 2) planned while `s1` built: trunk files, `s1`'s row (branch, cut), the plan owning `owned`,
    and the read line (trunk head, `s1`'s head). `s1` has not landed yet. The header then moves to wave 2 (the
    boundary, where a plain `recheck` runs) unless `boundary` is False: the header stays in wave 1."""
    wave = _early(tmp_path, monkeypatch, "per-slice")
    _trunk_commit(wave, TRUNK_FILES)
    base = _git(wave.home, "rev-parse", f"{wave.sha['s1']}^")
    _edit(wave, lambda state: rs.apply_set(state, "slice", "s1", ["branch=feature/s1", f"base-sha={base}"]))
    _plan_owning(wave, owned)
    _read_line(wave)
    if boundary:
        _edit(wave, lambda state: state.header.update({"wave": "2"}))
    return wave


def _facts(wave: Wave) -> dict[str, Any]:
    return rs.recheck_facts(wave.state(), wave.home, LATER)


@needs_git
def test_recheck_stands_without_a_seam_change(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wave = _early_planned(tmp_path, monkeypatch)
    trunk_read = _git(wave.home, "rev-parse", "HEAD")
    # the trunk moves on by files the plan does not rely on, and `s1` lands: new on the trunk, but as the planner read it
    _trunk_commit(wave, {"other/x.txt": "x2\n", "unrelated/new.txt": "n\n"})
    _land_s1(wave)
    assert _git(wave.home, "rev-parse", "HEAD") != trunk_read, "a HEAD against the read trunk would see a change"
    facts = _facts(wave)
    assert facts["stands"] is True and facts["files"] == []
    assert facts["commits"]["trunk_read"] == trunk_read and facts["commits"]["reads"] == {"s1": wave.sha["s1"]}
    assert rs.early_plan_standing(wave.state(), LATER)[1] is None, "the facts write nothing"
    out = rs.recheck(wave.state(), wave.home, LATER)
    assert out["stands"] is True and out["log"] == f"early plan {LATER}: stands"
    assert wave.log()[-1].endswith(f" early plan {LATER}: stands")
    reads, verdict = rs.early_plan_standing(wave.state(), LATER)
    assert reads is not None and verdict == "stands"
    assert not [line for line in wave.log() if " agent " in line], "no agent is started"


CASES = {
    # case: (files-owned, the work after the read, the files the re-check lists)
    "integration-seam": ("lib/**, app.txt", "seam", ["s1.txt"]),
    "pushed-after-read": ("lib/**, app.txt", "pushed", ["s1.txt", "s1b.txt"]),
    "glob-existing": ("lib/**, app.txt", {"lib/b.py": "b2\n", "other/x.txt": "x2\n"}, ["lib/b.py"]),
    "glob-new": ("lib/**, app.txt", {"lib/new.py": "n\n"}, ["lib/new.py"]),
    "plain-entry": ("lib/**, app.txt", {"app.txt": "app2\n"}, ["app.txt"]),
    # (a file the read commits all hold: `s1`'s cut is older than the trunk files, whose absence there is a version)
    "deleted": ("lib/**, README.md", {"README.md": None}, ["README.md"]),
    # a file at the read trunk that `s1` never touched, its cut older than the file: the absence at `s1`'s head is no version
    "deleted-untouched": ("lib/**, app.txt", {"lib/a.py": None}, ["lib/a.py"]),
    "changed-untouched": ("lib/**, app.txt", {"app.txt": "app3\n"}, ["app.txt"]),
    "directory-entry": ("lib", {"lib/b.py": "b2\n", "app.txt": "app2\n"}, ["lib/b.py"]),
    # a file `s1` added, landed, then deleted by a later trunk commit: the trunk's read (absent) is no version of it
    "s1-file-deleted": ("lib/**, app.txt", "s1-deleted", ["s1.txt"]),
}


@needs_git
@pytest.mark.parametrize("case", list(CASES))
def test_recheck_lists_a_changed_relied_on_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    owned, work, expected = CASES[case]
    wave = _early_planned(tmp_path, monkeypatch, owned)
    trunk_read = _git(wave.home, "rev-parse", "HEAD")
    if work == "pushed":  # `s1` is pushed to after the planner read it: one file changed, one new
        scratch = wave.scratch("s1")
        _write_files(scratch, {"s1.txt": "s1 again\n", "s1b.txt": "b\n"})
        _git(scratch, "add", "s1.txt", "s1b.txt")
        _git(scratch, "commit", "-q", "-m", "s1 pushed after the read")
    if isinstance(work, dict):
        _trunk_commit(wave, work)
    _land_s1(wave)
    if work == "s1-deleted":
        _trunk_commit(wave, {"s1.txt": None})
    if work == "seam":  # the integration changes a file `s1` brought, after the merge, and an unrelated one
        _trunk_commit(wave, {"s1.txt": "s1 and the seam\n", "other/x.txt": "x2\n"})
    state_file = wave.state().path
    before = state_file.read_bytes()
    out = rs.recheck(wave.state(), wave.home, LATER)
    assert out["stands"] is False and out["files"] == expected
    assert out["commits"]["trunk_read"] == trunk_read and out["commits"]["landed"] == _git(wave.home, "rev-parse", "HEAD")
    assert out["commits"]["reads"] == {"s1": wave.sha["s1"]}
    assert out["commits"]["tips"] == {"s1": _git(wave.home, "rev-parse", "refs/heads/feature/s1")}
    assert "log" not in out and state_file.read_bytes() == before, "nothing is written until a verdict is given"
    assert rs.early_plan_standing(wave.state(), LATER)[1] is None


@needs_git
def test_recheck_waits_for_the_wave_under_per_slice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Under `per-slice` a built slice is merged, so the git rule never holds the re-check back: the slice's wave
    does. While `s2` of the header's wave is still to merge, `recheck` is refused and writes nothing; at the boundary
    the later merge of a relied-on file is caught."""
    wave = _early_planned(tmp_path, monkeypatch, boundary=False)  # header wave 1, `outsider` of wave 2 read `s1` early
    _land_s1(wave)
    state_file = wave.state().path
    before = state_file.read_bytes()
    assert "wave boundary" in _refusal(lambda: rs.recheck(wave.state(), wave.home, LATER))
    assert "wave boundary" in _refusal(lambda: rs.recheck_facts(wave.state(), wave.home, LATER))
    assert "wave boundary" in _refused(run_cli(wave.home, "recheck", LATER))
    assert state_file.read_bytes() == before, "a refusal writes nothing"
    assert rs.early_plan_standing(wave.state(), LATER)[1] is None
    # `s2`, the other slice of wave 1, merges later with a change to a file the plan owns
    _trunk_commit(wave, {"lib/b.py": "b by s2\n"})
    _edit(wave, lambda state: state.header.update({"wave": "2"}))  # the boundary
    out = rs.recheck(wave.state(), wave.home, LATER)
    assert out["stands"] is False and out["files"] == ["lib/b.py"]
    assert rs.early_plan_standing(wave.state(), LATER)[1] is None, "nothing is written until a verdict is given"
    # a verdict keeps its own rules: no wave refusal
    early = _early_planned(tmp_path / "v", monkeypatch)
    _land_s1(early)
    assert rs.recheck(early.state(), early.home, LATER, "rechecked")["log"] == f"early plan {LATER}: rechecked"


@needs_git
def test_recheck_verdict_line_and_refusals(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wave = _early_planned(tmp_path, monkeypatch)
    state_file = wave.state().path
    before = state_file.read_bytes()

    def refused(*args: Any) -> str:
        message = _refusal(lambda: rs.recheck(wave.state(), wave.home, LATER, *args))
        assert state_file.read_bytes() == before, "a refusal writes nothing"
        return message

    assert "s1 not on the trunk" in refused()
    assert "s1 not on the trunk" in refused("rechecked"), "a verdict is refused too while a waited-on slice is off the trunk"
    _land_s1(wave)
    before = state_file.read_bytes()
    plan = wave.home / "docs" / "plans" / f"2026-12-01-{LATER}.md"
    text = plan.read_text(encoding="utf-8")
    plan.unlink()
    assert "no plan to re-check" in refused()
    plan.write_text(text, encoding="utf-8")
    assert "--verdict" in refused("stands"), "`stands` is written only by the plain call"
    reads, _ = rs.early_plan_standing(wave.state(), LATER)
    assert reads is not None
    # the verdict
    out = rs.recheck(wave.state(), wave.home, LATER, "rechecked")
    assert out["log"] == f"early plan {LATER}: rechecked" and wave.log()[-1].endswith(f" early plan {LATER}: rechecked")
    assert rs.early_plan_standing(wave.state(), LATER)[1] == "rechecked"
    before = state_file.read_bytes()
    assert "the verdict `rechecked` is already written" in refused()
    assert "already" in refused("blocked") and "already" in refused("rechecked")
    # a restarted planner reads again: the re-check is open again; a line that is not the strict one is no verdict
    wave.log_line(f"early plan {LATER}: trunk {reads['trunk']}, s1 {wave.sha['s1']}")
    for loose in (f"early plan {LATER}: stands ", f"the early plan {LATER}: stands", f"early plan {LATER}: stood"):
        wave.log_line(loose)
    assert rs.early_plan_standing(wave.state(), LATER)[1] is None
    assert rs.recheck(wave.state(), wave.home, LATER)["log"] == f"early plan {LATER}: stands"
    before = state_file.read_bytes()
    assert "already" in refused()
    # a slice with no read line, and an unknown one
    before = state_file.read_bytes()
    assert "no early plan read line" in _refusal(lambda: rs.recheck(wave.state(), wave.home, "s2"))
    assert "nope" in _refusal(lambda: rs.recheck(wave.state(), wave.home, "nope"))
    assert state_file.read_bytes() == before
    # `blocked`: the agent's verdict, whatever the list
    other = _early_planned(tmp_path / "b", monkeypatch)
    _trunk_commit(other, {"lib/b.py": "b2\n"})
    _land_s1(other)
    assert rs.recheck(other.state(), other.home, LATER)["files"] == ["lib/b.py"]
    assert rs.recheck(other.state(), other.home, LATER, "blocked")["log"] == f"early plan {LATER}: blocked"
    assert rs.early_plan_standing(other.state(), LATER)[1] == "blocked"
    # before the slice's wave the plain re-check is refused (nothing written); the verdict is not
    early = _early_planned(tmp_path / "e", monkeypatch, boundary=False)
    _land_s1(early)
    early_file = early.state().path
    kept = early_file.read_bytes()
    assert "wave boundary" in _refusal(lambda: rs.recheck(early.state(), early.home, LATER))
    assert early_file.read_bytes() == kept
    assert rs.recheck(early.state(), early.home, LATER, "blocked")["log"] == f"early plan {LATER}: blocked"


@needs_git
def test_recheck_lists_a_file_the_integration_reverted_to_the_trunks_old_blob(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    wave = _early_planned(tmp_path, monkeypatch, boundary=False)
    scratch = wave.scratch("s1")  # `s1` is cut from the trunk as it is now, then changes `lib/b.py`
    _git(scratch, "merge", "-q", "--no-edit", "main")
    _edit(wave, lambda state: rs.apply_set(state, "slice", "s1", [f"base-sha={_git(wave.home, 'rev-parse', 'main')}"]))
    _write_files(scratch, {"lib/b.py": "b by s1\n"})
    _git(scratch, "add", "lib/b.py")
    _git(scratch, "commit", "-q", "-m", "s1 changes b")
    wave.sha["s1"] = _git(wave.home, "rev-parse", "refs/heads/feature/s1")
    _read_line(wave)
    _edit(wave, lambda state: state.header.update({"wave": "2"}))  # the boundary: a plain `recheck` runs
    _land_s1(wave)
    assert _facts(wave)["stands"] is True
    _trunk_commit(wave, {"lib/b.py": "b\n"})  # the integration undoes `s1`'s change: the trunk's old blob again
    facts = _facts(wave)
    assert facts["stands"] is False and facts["files"] == ["lib/b.py"]


@needs_git
def test_recheck_refuses_a_waited_on_slice_with_no_usable_base(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wave = _early_planned(tmp_path, monkeypatch)
    _land_s1(wave)
    state_file = wave.state().path
    for base in ("", "f" * 40):
        _edit(wave, lambda state: rs.apply_set(state, "slice", "s1", [f"base-sha={base}"]))
        before = state_file.read_bytes()
        assert _refusal(lambda: rs.recheck(wave.state(), wave.home, LATER))
        assert _refusal(lambda: rs.recheck(wave.state(), wave.home, LATER, "rechecked"))
        assert state_file.read_bytes() == before
    # past the git rule (a trunk that holds the branch), a base that is not a commit is still refused by name
    state = wave.state()
    before = state_file.read_bytes()
    with monkeypatch.context() as patch:
        patch.setattr(rs, "branch_merged", lambda *args: True)
        assert "base-sha of slice s1" in _refusal(lambda: rs.recheck_facts(state, wave.home, LATER))
    assert state_file.read_bytes() == before


@needs_git
def test_recheck_recovers_a_blocked_verdict_and_blocks_without_a_plan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wave = _early_planned(tmp_path, monkeypatch)
    state_file = wave.state().path
    plan = wave.home / "docs" / "plans" / f"2026-12-01-{LATER}.md"
    text = plan.read_text(encoding="utf-8")
    plan.unlink()
    before = state_file.read_bytes()
    assert "not on the trunk" in _refusal(lambda: rs.recheck(wave.state(), wave.home, LATER, "blocked"))
    assert state_file.read_bytes() == before
    _land_s1(wave)
    # `blocked` needs no plan on disk: the re-check agent that blocks may leave none
    assert rs.recheck(wave.state(), wave.home, LATER, "blocked")["log"] == f"early plan {LATER}: blocked"
    assert rs.early_plan_standing(wave.state(), LATER)[1] == "blocked"
    before = state_file.read_bytes()
    assert "already written" in _refusal(lambda: rs.recheck(wave.state(), wave.home, LATER))
    assert "already written" in _refusal(lambda: rs.recheck(wave.state(), wave.home, LATER, "blocked"))
    assert "no plan to re-check" in _refusal(lambda: rs.recheck(wave.state(), wave.home, LATER, "rechecked"))
    assert state_file.read_bytes() == before
    # the plan is made again: `rechecked` replaces the block, and the reader takes the last verdict
    plan.write_text(text, encoding="utf-8")
    assert rs.recheck(wave.state(), wave.home, LATER, "rechecked")["log"] == f"early plan {LATER}: rechecked"
    assert rs.early_plan_standing(wave.state(), LATER)[1] == "rechecked"
    before = state_file.read_bytes()
    assert "already written" in _refusal(lambda: rs.recheck(wave.state(), wave.home, LATER, "rechecked"))
    assert "already written" in _refusal(lambda: rs.recheck(wave.state(), wave.home, LATER, "blocked"))
    assert state_file.read_bytes() == before
    # only `blocked` is replaceable: a `stands` is final
    other = _early_planned(tmp_path / "o", monkeypatch)
    _land_s1(other)
    assert rs.recheck(other.state(), other.home, LATER)["log"].endswith("stands")
    assert "already written" in _refusal(lambda: rs.recheck(other.state(), other.home, LATER, "rechecked"))


@needs_git
def test_a_plan_picked_up_after_an_early_read_is_rechecked_and_dispatched(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The step 5.3 pick-up of a slice whose planner read early (an early planner ended blocked, then a plan is
    picked up after landing): the re-check runs, and the slice is dispatchable after `stands` or `rechecked`."""
    wave = _planned_for_dispatch(tmp_path, monkeypatch)
    sha = _git(wave.home, "rev-parse", "HEAD")
    wave.log_line(f"early plan {LATER}: trunk {sha}, s1 {wave.sha['s1']}")
    wave.log_line(f"early plan {LATER}: blocked")  # the early planner ended blocked
    out = _now(wave)
    assert out["waiting"][LATER] == "re-check blocked" and LATER not in [d["id"] for d in out["dispatch"]]
    assert rs.recheck(wave.state(), wave.home, LATER, "rechecked")["log"].endswith("rechecked")
    out = _now(wave)
    assert LATER in [d["id"] for d in out["dispatch"]] and LATER not in out["waiting"]
    # a read line with no verdict, a plan picked up outside step 3.2: the plain re-check runs
    fresh = _planned_for_dispatch(tmp_path / "f", monkeypatch)
    fresh.log_line(f"early plan {LATER}: trunk {_git(fresh.home, 'rev-parse', 'HEAD')}, s1 {fresh.sha['s1']}")
    assert _now(fresh)["waiting"][LATER] == "re-check due"
    assert rs.recheck(fresh.state(), fresh.home, LATER)["log"].endswith("stands")
    assert LATER in [d["id"] for d in _now(fresh)["dispatch"]]


@needs_git
def test_recheck_command_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wave = _early_planned(tmp_path, monkeypatch)
    state_file = wave.state().path
    before = state_file.read_bytes()
    assert "not on the trunk" in _refused(run_cli(wave.home, "recheck", LATER))
    assert "no early plan read line" in _refused(run_cli(wave.home, "recheck", "s2"))
    assert state_file.read_bytes() == before
    _trunk_commit(wave, {"lib/b.py": "b2\n"})
    _land_s1(wave)
    listed = _payload(run_cli(wave.home, "recheck", LATER))
    assert listed["stands"] is False and listed["files"] == ["lib/b.py"]
    assert listed["commits"]["landed"] == _git(wave.home, "rev-parse", "HEAD")
    assert state_file.read_bytes() == before
    assert run_cli(wave.home, "recheck", LATER, "--verdict", "stands").returncode != 0
    assert state_file.read_bytes() == before
    done = _payload(run_cli(wave.home, "recheck", LATER, "--verdict", "rechecked"))
    assert done["log"] == f"early plan {LATER}: rechecked"
    assert rs.early_plan_standing(wave.state(), LATER)[1] == "rechecked"
    assert "already" in _refused(run_cli(wave.home, "recheck", LATER))
    # the plain call writes `stands` when nothing changed
    clean = _early_planned(tmp_path / "clean", monkeypatch)
    _land_s1(clean)
    standing = _payload(run_cli(clean.home, "recheck", LATER))
    assert standing["stands"] is True and standing["log"] == f"early plan {LATER}: stands"
    assert clean.log()[-1].endswith(f" early plan {LATER}: stands")


def _planned_for_dispatch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Wave:
    """`outsider` planned and on the trunk (its wave 2 has come), `s1` merged; no read line."""
    wave = _early(tmp_path, monkeypatch, "per-slice")
    _build(wave)
    _plan_on_disk(wave)
    plan = f"docs/plans/2026-12-01-{LATER}.md"
    _edit(wave, lambda state: rs.apply_set(state, "slice", LATER, [f"plan={plan}"]))
    _git(wave.home, "add", "docs")
    _git(wave.home, "commit", "-q", "-m", "Plan outsider early")
    _git(wave.home, "push", "-q", "origin", "main")
    _edit(wave, lambda state: state.header.update({"wave": "2"}))
    return wave


@needs_git
def test_dispatch_holds_a_slice_whose_recheck_is_due(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wave = _planned_for_dispatch(tmp_path, monkeypatch)
    sha = _git(wave.home, "rev-parse", "HEAD")
    read = f"early plan {LATER}: trunk {sha}, s1 {wave.sha['s1']}"
    out = _now(wave)  # no read line: as before
    assert LATER in [d["id"] for d in out["dispatch"]] and LATER not in out["waiting"]
    wave.log_line(read)
    out = _now(wave)  # the wave has come, the re-check is due
    assert LATER not in [d["id"] for d in out["dispatch"]] and out["waiting"][LATER] == "re-check due"
    for verdict in ("stands", "rechecked"):
        wave.log_line(f"early plan {LATER}: {verdict}")
        out = _now(wave)
        assert LATER in [d["id"] for d in out["dispatch"]] and LATER not in out["waiting"], verdict
        wave.log_line(read)  # a restarted planner reads again: due again
        assert _now(wave)["waiting"][LATER] == "re-check due"
    wave.log_line(f"early plan {LATER}: blocked")
    out = _now(wave)  # the row is not blocked yet (a crash before `set slice blocked=`): still held
    assert LATER not in [d["id"] for d in out["dispatch"]] and out["waiting"][LATER] == "re-check blocked"
    _edit(wave, lambda state: rs.apply_set(state, "slice", LATER, ["blocked=the plan cannot stand"]))
    out = _now(wave)
    assert LATER not in [d["id"] for d in out["dispatch"]] and out["waiting"][LATER].startswith("blocked:")
    # a verdict written before the read line does not release it; free text neither
    other = _planned_for_dispatch(tmp_path / "o", monkeypatch)
    other.log_line(f"early plan {LATER}: stands")
    other.log_line(read)
    assert _now(other)["waiting"][LATER] == "re-check due"
    other.log_line(f"the early plan {LATER}: stands")
    assert _now(other)["waiting"][LATER] == "re-check due"
    out = _payload(run_cli(other.home, "dispatch"))
    assert out["waiting"][LATER] == "re-check due" and LATER not in [d["id"] for d in out["dispatch"]]


@needs_git
def test_recheck_agent_stays_in_agents_and_screens_show_the_early_plan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wave = _planned_for_dispatch(tmp_path, monkeypatch)
    name = f"plan-{LATER}"
    _agent_line(wave, name, "planner")
    statuses = {item["id"]: item["status"] for item in rs.gather_status(wave.home, None, None, use_gh=False)["slices"]}
    assert statuses[LATER] == "planned"
    assert [e["name"] for e in rs.gather_agents(wave.state(), statuses, False)] == [], "no read line: moved on, as before"
    assert [p["id"] for p in _now(wave)["planning"]] == []
    sha = _git(wave.home, "rev-parse", "HEAD")
    wave.log_line(f"early plan {LATER}: trunk {sha}, s1 {wave.sha['s1']}")
    assert [e["name"] for e in rs.gather_agents(wave.state(), statuses, False)] == [name], "the re-check agent shows"
    assert [p["id"] for p in _now(wave)["planning"]] == [LATER]
    items = {item["id"]: item for item in rs.slice_screens(wave.state())}
    assert items[LATER]["early_plan"] == {"trunk": sha, "reads": {"s1": wave.sha["s1"]}, "verdict": None}
    assert items["s1"]["early_plan"] is None
    wave.log_line(f"early plan {LATER}: stands")
    assert {i["id"]: i for i in rs.slice_screens(wave.state())}[LATER]["early_plan"]["verdict"] == "stands"
    assert [e["name"] for e in rs.gather_agents(wave.state(), statuses, False)] == [], "the verdict moves it on"
    shown = _payload(run_cli(wave.home, "screens", "--text"))
    assert {i["id"]: i for i in shown["slices"]}[LATER]["early_plan"]["verdict"] == "stands"
    assert rs.screens_text([{**i, "early_plan": None} for i in rs.slice_screens(wave.state())]) == shown["text"]


@needs_git
def test_kickoff_recheck_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wave = _early_planned(tmp_path, monkeypatch)
    state_file = wave.state().path
    before = state_file.read_bytes()
    assert "not on the trunk" in _refused(run_cli(wave.home, "kickoff", "recheck", LATER))
    _trunk_commit(wave, {"lib/b.py": "b2\n", "app.txt": "app2\n"})
    _land_s1(wave)
    prompt = tmp_path / "recheck.md"
    done = _payload(run_cli(wave.home, "kickoff", "recheck", LATER, "--prompt-to", str(prompt)))
    assert done["kind"] == "recheck" and done["prompt_to"] == prompt.resolve().as_posix()
    assert state_file.read_bytes() == before, "a kickoff writes no Log line"
    text = prompt.read_text(encoding="utf-8")
    assert "$" not in text
    trunk_read = rs.early_plan_standing(wave.state(), LATER)[0]["trunk"]
    for needle in (
        "`app.txt`, `lib/b.py`", f"`{trunk_read}`", f"`{wave.sha['s1']}`", f"`{_git(wave.home, 'rev-parse', 'HEAD')}`",
        f"docs/plans/2026-12-01-{LATER}.md", f"docs/specs/2026-12-01-{LATER}-design.md", "## Re-check", "- codex: off",
        f"report-plan-{LATER}.md",
    ):
        assert needle in text, needle
    assert f"{rs.state_command()} handoff docs/plans/2026-12-01-{LATER}.md" in text
    # nothing changed: no kickoff (the plain `recheck` writes `stands`); a verdict given: no kickoff
    clean = _early_planned(tmp_path / "clean", monkeypatch)
    _land_s1(clean)
    assert f"run `recheck {LATER}`" in _refused(run_cli(clean.home, "kickoff", "recheck", LATER))
    wave.log_line(f"early plan {LATER}: rechecked")
    assert "already" in _refused(run_cli(wave.home, "kickoff", "recheck", LATER))
    no_read = _early(tmp_path / "n", monkeypatch)
    assert "no early plan read line" in _refused(run_cli(no_read.home, "kickoff", "recheck", LATER))
