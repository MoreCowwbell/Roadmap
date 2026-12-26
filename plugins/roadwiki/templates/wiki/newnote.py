#!/usr/bin/env python3
"""Create a raw note in this repo wiki. Usage: python3 docs/wiki/newnote.py --author <a> --slug <s>

Finds wiki_compile.py in the roadwiki plugin's scripts folder: $ROADWIKI_SCRIPTS, else the
newest installed copy in the Claude Code plugin folders.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = "wiki_compile.py"


def find_roadwiki_scripts() -> Path | None:
    """$ROADWIKI_SCRIPTS when it names a folder, else the newest
    <cache>/<marketplace>/roadwiki/<version>/scripts, where <cache> is
    $CLAUDE_CODE_PLUGIN_CACHE_DIR/cache, else $CLAUDE_CONFIG_DIR/plugins/cache, else
    ~/.claude/plugins/cache. A version marked .orphaned_at (a superseded copy
    awaiting cleanup) is used only when no other is installed. A copy that came with the
    user's claude.ai account counts after an installed one: it lies in
    <config>/plugins/synced/<account>/roadwiki, or roadwiki~g<n> after an update."""
    named = os.environ.get("ROADWIKI_SCRIPTS", "")
    if named and Path(named).expanduser().is_dir():
        return Path(named).expanduser()
    if os.environ.get("CLAUDE_CODE_PLUGIN_CACHE_DIR"):
        cache = Path(os.environ["CLAUDE_CODE_PLUGIN_CACHE_DIR"]).expanduser() / "cache"
    elif os.environ.get("CLAUDE_CONFIG_DIR"):
        cache = Path(os.environ["CLAUDE_CONFIG_DIR"]).expanduser() / "plugins" / "cache"
    else:
        cache = Path.home() / ".claude" / "plugins" / "cache"
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").expanduser()
    synced = [p / "scripts" for p in (config / "plugins" / "synced").glob("*/roadwiki*")
              if p.name.split("~")[0] == "roadwiki"]
    found = []
    for scripts in [*cache.glob("*/roadwiki/*/scripts"), *synced]:
        try:
            if scripts.is_dir():
                live = not (scripts.parent / ".orphaned_at").exists()
                found.append(((live, scripts not in synced, scripts.stat().st_mtime), scripts))
        except OSError:
            continue
    return max(found, key=lambda f: f[0])[1] if found else None


def main() -> int:
    scripts = find_roadwiki_scripts()
    if scripts is None or not (scripts / SCRIPT).exists():
        print("wiki_compile.py not found: install the roadwiki plugin")
        return 1
    return subprocess.call(
        [sys.executable, "-I", str(scripts / SCRIPT), "--wiki", str(HERE), "newnote", *sys.argv[1:]])


if __name__ == "__main__":
    sys.exit(main())
