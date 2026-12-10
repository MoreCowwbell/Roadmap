#!/usr/bin/env python3
"""A stand-in for the GitHub CLI in the doctor tests.

The tests start it through a shim named `gh.cmd` (win32) or `gh` (elsewhere) that runs this
file with the test's own interpreter, so `shutil.which("gh")` finds it like the real one.

- `--version`: prints `gh version 2.62.0 (2026-01-01)` and the release URL, as the real one.
- `auth status --hostname github.com`: exits env `FAKE_GH_AUTH_EXIT` (default 0), with the
  real one's first line.
- `auth status` without `--hostname`: as above, but exits 1 when env `FAKE_GH_OTHER_HOST_BAD`
  is set (the real one fails when any stored login, on any host, is bad).
"""

from __future__ import annotations

import os
import sys


def main(argv: list) -> int:
    if argv[:1] == ["--version"]:
        print("gh version 2.62.0 (2026-01-01)")
        print("https://github.com/cli/cli/releases/tag/v2.62.0")
        return 0
    if argv[:2] == ["auth", "status"]:
        code = int(os.environ.get("FAKE_GH_AUTH_EXIT", "0"))
        if argv[2:] != ["--hostname", "github.com"] and os.environ.get("FAKE_GH_OTHER_HOST_BAD"):
            print("X Failed to log in to ghe.example.com: the token is invalid.", file=sys.stderr)
            return 1
        print("github.com" if code == 0 else "You are not logged into any GitHub hosts.", file=sys.stderr)
        return code
    print(f"fake gh: unknown command {' '.join(argv)}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
