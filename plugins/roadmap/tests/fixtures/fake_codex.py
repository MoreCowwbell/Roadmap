#!/usr/bin/env python3
"""A stand-in for the `codex` program in the doctor tests.

The tests start it through a shim named `codex.cmd` (win32) or `codex` (elsewhere) that runs
this file with the test's own interpreter, so `shutil.which("codex")` finds it like the real one.

- `login status`: exits env `FAKE_CODEX_LOGIN_EXIT` (default 0), with the real one's line
  (`Logged in using ChatGPT`, or `Not logged in`, which the real one prints with exit 1).
"""

from __future__ import annotations

import os
import sys


def main(argv: list) -> int:
    if argv[:2] == ["login", "status"]:
        code = int(os.environ.get("FAKE_CODEX_LOGIN_EXIT", "0"))
        print("Logged in using ChatGPT" if code == 0 else "Not logged in", file=sys.stderr)
        return code
    print(f"fake codex: unknown command {' '.join(argv)}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
