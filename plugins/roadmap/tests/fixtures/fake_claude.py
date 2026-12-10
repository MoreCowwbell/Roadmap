#!/usr/bin/env python3
"""A stand-in for the `claude` CLI in the roadmap tests.

The tests start it through a shim named `claude.cmd` (win32) or `claude` (elsewhere) that runs
this file with the test's own interpreter, so `shutil.which("claude")` finds it like the real one.

- `plugin list --json`: prints the content of the file env `FAKE_CLAUDE_LIST` names (`[]` when
  unset or missing), the shape `claude plugin list --json` prints.
- `--version`: prints env `FAKE_CLAUDE_VERSION` (default `2.1.332 (Claude Code)`).
- `plugin configure roadmap@cowwbell --values-stdin`: reads a JSON object of strings on stdin and
  merges it into `pluginConfigs["roadmap@cowwbell"].options` of `$CLAUDE_CONFIG_DIR/settings.json`,
  keeping the keys it does not name, as the real one does. A key
  this plugin's `userConfig` does not declare, or a value outside its `options`, saves nothing
  and exits 1 with `Failed to save configuration: ...`.

Env `FAKE_CLAUDE_LOG=<file>`: every call appends one line, its arguments joined by spaces, so a
test can count how often the CLI was asked. Env `FAKE_CLAUDE_EXIT=<n>`: print nothing, exit n.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

MANIFEST = Path(__file__).resolve().parents[2] / ".claude-plugin" / "plugin.json"


def configure(plugin_id: str) -> int:
    try:
        values = json.loads(sys.stdin.read())
    except ValueError:
        values = None
    if not isinstance(values, dict) or not all(isinstance(v, str) for v in values.values()):
        print("The input on stdin isn't a JSON object of strings.", file=sys.stderr)
        return 1
    declared = json.loads(MANIFEST.read_text(encoding="utf-8")).get("userConfig", {})
    for key, value in values.items():
        options = declared.get(key, {}).get("options") if key in declared else None
        if key not in declared or (options and value not in options):
            print(f"Failed to save configuration: {key}", file=sys.stderr)
            return 1
    path = Path(os.environ["CLAUDE_CONFIG_DIR"]) / "settings.json"
    data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    stored = data.setdefault("pluginConfigs", {}).setdefault(plugin_id, {}).setdefault("options", {})
    stored.update(values)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print("Configuration saved. Restart Claude Code to apply it.")
    return 0


def main(argv: list[str]) -> int:
    log = os.environ.get("FAKE_CLAUDE_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as handle:
            handle.write(" ".join(argv) + "\n")
    forced = os.environ.get("FAKE_CLAUDE_EXIT")
    if forced:
        return int(forced)
    if argv[:1] == ["--version"]:
        print(os.environ.get("FAKE_CLAUDE_VERSION", "2.1.332 (Claude Code)"))
        return 0
    if argv[:3] == ["plugin", "list", "--json"]:
        listing = os.environ.get("FAKE_CLAUDE_LIST", "")
        path = Path(listing) if listing else None
        sys.stdout.write(path.read_text(encoding="utf-8") if path and path.is_file() else "[]")
        sys.stdout.write("\n")
        return 0
    if argv[:2] == ["plugin", "configure"] and argv[3:] == ["--values-stdin"]:
        return configure(argv[2])
    print(f"fake claude: unknown command {' '.join(argv)}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
