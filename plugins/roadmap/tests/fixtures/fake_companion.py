#!/usr/bin/env python3
"""A stand-in for the Codex companion (`codex-companion.mjs`) in the roadmap tests.

It prints the line shapes the real companion prints:

- `task --background --prompt-file <f>`: `<title> started in the background as <jobId>. Check
  /codex:status <jobId> for progress.`
- `status <jobId> --json`: one JSON object with a top-level `status`
  (`queued|running|completed|failed|cancelled`).
- `result <jobId>`: the result text.
- `cancel <jobId>`: `Cancelled <jobId>.`; with env `FAKE_CODEX_CANCEL_LOG=<file>` the job id is
  appended to that file, one line per call.

Env `FAKE_CODEX_MODE` picks the behaviour (default `completed`):

- `completed`     the job completes; `result` prints `OK`
- `failed`        `status` reports `failed`
- `cancelled`     `status` reports `cancelled`
- `hang`          `status` reports `running` forever
- `empty`         `task` prints nothing and exits 0
- `junk`          `status` prints `not json` forever
- `crash`         `task` exits 2 with a message on stderr
- `empty-result`  the job completes; `result` prints nothing

Env `FAKE_CODEX_RUNNING=<n>` with `FAKE_CODEX_COUNTER=<file>`: the first n status polls report
`running` before the mode's own answer.

Env `FAKE_CODEX_HANG_AT=<command>[,<command>]` (`task`, `status`, `result` or `cancel`): each such call sleeps ten
minutes before it answers; the others answer as the mode says.

Env `FAKE_CODEX_STARTED=<file>`: each `task` that starts a job appends one line to that file, so a
test counts the jobs the companion started.

Env `FAKE_CODEX_PID=<n>`: `status` also reports `"job": {"pid": <n>}` beside the status.

Env `FAKE_CODEX_QUEUED_JOBS=<n>` with `FAKE_CODEX_STARTED`: while at most n jobs have been started,
`status` reports `queued` (with the `FAKE_CODEX_PID` pid, if set); once more have been started, it
reports `completed` and names no pid.

Env `FAKE_CODEX_FAIL_FIRST_STATUS=<file>`: the first `status` call (the file does not exist yet)
creates the file and exits 1; later calls answer as the mode says.

Env `FAKE_CODEX_STATUS_S=<seconds>`: every `status` call sleeps that long before it answers.

Env `FAKE_CODEX_ENV_OUT=<file>`: every call writes the values of `MSYS_NO_PATHCONV` and
`MSYS2_ARG_CONV_EXCL` it sees to that file (`None` when unset).

Env `FAKE_CODEX_WORKER_S=<seconds>` with `FAKE_CODEX_WORKER_PID=<file>`: `task` first starts a
worker that holds this process's stdout and stderr for that many seconds, as the real
companion's detached worker does on Windows, and writes the worker's pid to the file. The worker
ends early once `<file>.stop` exists, so a test ends it without signalling a pid that may be
another process's by then.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

JOB_ID = "task-fake01-abc123"


def _with_pid(data: dict) -> dict:
    pid = os.environ.get("FAKE_CODEX_PID")
    return {**data, "job": {"pid": int(pid)}} if pid else data


def _status(mode: str) -> str:
    if mode == "junk":
        return "not json"
    counter = os.environ.get("FAKE_CODEX_COUNTER")
    running = int(os.environ.get("FAKE_CODEX_RUNNING", "0") or "0")
    if counter and running:
        path = Path(counter)
        seen = int(path.read_text(encoding="utf-8") or "0") if path.is_file() else 0
        path.write_text(str(seen + 1), encoding="utf-8")
        if seen < running:
            return json.dumps(_with_pid({"status": "running"}))
    queued_jobs = int(os.environ.get("FAKE_CODEX_QUEUED_JOBS", "0") or "0")
    started = os.environ.get("FAKE_CODEX_STARTED")
    if queued_jobs and started and Path(started).is_file():
        if len(Path(started).read_text(encoding="utf-8").split()) <= queued_jobs:
            return json.dumps(_with_pid({"status": "queued"}))
        return json.dumps({"status": "completed"})  # the later jobs run (no pid named)
    state = {"failed": "failed", "cancelled": "cancelled", "hang": "running"}.get(mode, "completed")
    return json.dumps(_with_pid({"status": state}))


def main(argv: list[str]) -> int:
    mode = os.environ.get("FAKE_CODEX_MODE", "completed")
    if not argv:
        print("usage: fake_companion.py task|status|result|cancel ...", file=sys.stderr)
        return 1
    command, rest = argv[0], argv[1:]
    env_out = os.environ.get("FAKE_CODEX_ENV_OUT")
    if env_out:
        Path(env_out).write_text(
            f"MSYS_NO_PATHCONV={os.environ.get('MSYS_NO_PATHCONV')}\n"
            f"MSYS2_ARG_CONV_EXCL={os.environ.get('MSYS2_ARG_CONV_EXCL')}\n",
            encoding="utf-8",
        )
    if command in os.environ.get("FAKE_CODEX_HANG_AT", "").split(","):
        time.sleep(600)
    if command == "task":
        if "--background" not in rest or "--prompt-file" not in rest:
            print("fake companion: task needs --background --prompt-file <f>", file=sys.stderr)
            return 4
        prompt = Path(rest[rest.index("--prompt-file") + 1])
        if not prompt.is_file() or not prompt.read_text(encoding="utf-8").strip():
            print(f"fake companion: empty or missing prompt file {prompt}", file=sys.stderr)
            return 3
        if mode == "crash":
            print("fake companion: boom", file=sys.stderr)
            return 2
        if mode == "empty":
            return 0
        worker_s = os.environ.get("FAKE_CODEX_WORKER_S")
        if worker_s:
            sys.stdout.flush()
            stop = os.environ["FAKE_CODEX_WORKER_PID"] + ".stop"
            wait = (f"import os, time; end = time.monotonic() + {float(worker_s)}\n"
                    f"while time.monotonic() < end and not os.path.exists({stop!r}): time.sleep(0.1)")
            worker = subprocess.Popen(
                [sys.executable, "-c", wait],
                stdin=subprocess.DEVNULL, stdout=sys.stdout, stderr=sys.stderr,
            )
            Path(os.environ["FAKE_CODEX_WORKER_PID"]).write_text(str(worker.pid), encoding="utf-8")
        started = os.environ.get("FAKE_CODEX_STARTED")
        if started:
            with open(started, "a", encoding="utf-8") as handle:
                handle.write(JOB_ID + chr(10))
        print(f"Codex Task started in the background as {JOB_ID}. Check /codex:status {JOB_ID} for progress.")
        return 0
    if command == "status":
        if rest[:1] != [JOB_ID] or "--json" not in rest:
            print(f"No job found for {rest[:1]!r}.", file=sys.stderr)
            return 1
        marker = os.environ.get("FAKE_CODEX_FAIL_FIRST_STATUS")
        if marker and not Path(marker).exists():
            Path(marker).write_text("failed once", encoding="utf-8")
            print("fake companion: status failed", file=sys.stderr)
            return 1
        time.sleep(float(os.environ.get("FAKE_CODEX_STATUS_S", "0") or "0"))
        print(_status(mode))
        return 0
    if command == "result":
        if rest[:1] != [JOB_ID]:
            print(f"No job found for {rest[:1]!r}.", file=sys.stderr)
            return 1
        if mode != "empty-result":
            print("OK")
        return 0
    if command == "cancel":
        if rest[:1] != [JOB_ID]:
            print(f"No job found for {rest[:1]!r}.", file=sys.stderr)
            return 1
        log = os.environ.get("FAKE_CODEX_CANCEL_LOG")
        if log:
            with open(log, "a", encoding="utf-8") as handle:
                handle.write(JOB_ID + "\n")
        print(f"Cancelled {JOB_ID}.")
        return 0
    print(f"fake companion: unknown command {command}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
