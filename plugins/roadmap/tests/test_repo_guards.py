"""Repo-wide guards over everything that ships.

The walk happens at test time, so a skill, script or hook added later is covered the moment it
exists. Most guards skip every `tests/` folder. The three that walk the tests too, since their
fixtures ship, are the two shape guards (personal details, and unknown commands, variables and
config keys) and the organisation-name guard.
"""

from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path
from typing import Dict, Iterator, List, Set, Tuple

REPO = Path(__file__).resolve().parents[3]
PLUGINS = REPO / "plugins"
SKIP_DIRS = {"tests", "__pycache__", ".pytest_cache"}
# what the walk covers: every plugin, the marketplace, CI, and the top-level files that ship
SCAN_DIRS = ("plugins", ".claude-plugin", ".github")
SCAN_FILES = ("README.md", "LICENSE", ".gitignore", "pytest.ini", "requirements-dev.txt")

MARKETPLACE = json.loads((REPO / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
OWNER = MARKETPLACE["owner"]["name"]
MARKET = MARKETPLACE["name"]
REPO_NAME = "Roadmap"

INTERPRETER = "If `python3` is not found (usual on Windows), run the same command with `python`."

# Bare `python` forms that stay, each by exact file and command prefix.
# 1. A user project's own check and verify commands, given as examples: verify.py runs them under
#    cmd.exe on Windows and /bin/sh elsewhere, and a lead runs them inside the project's
#    environment, where a Windows venv has `python` and no `python3`. No skill runs these itself.
BARE_PYTHON_ALLOWED: Dict[str, Tuple[str, ...]] = {
    "plugins/contract/skills/contract/SKILL.md": ("python -m pytest",),  # 1
    "plugins/roadmap/references/handoff-block.md": ("python -m pytest",),  # 1
    "plugins/contract/scripts/verify.py": ("python -m pytest", "python -m app"),  # 1
}

# The standard-library top-level modules the shipped Python imports. A new import fails the
# test until it is added here; on Python 3.10+ this set is itself checked against
# sys.stdlib_module_names, which Python 3.9 does not have.
STDLIB_USED = frozenset({
    "__future__", "argparse", "collections", "dataclasses", "datetime", "difflib", "fcntl",
    "ctypes", "fnmatch", "hashlib", "http", "importlib", "json", "logging", "math", "msvcrt", "os", "pathlib", "re", "secrets",
    "select", "shlex", "shutil", "signal", "socket", "stat", "string", "subprocess", "sys", "tempfile",
    "threading", "time", "typing", "urllib", "webbrowser",
})
# a module of another plugin, reached through plugin_paths.plugin_root("<plugin>") or
# plugin_paths.plugin_path("<plugin>", ...)
CROSS_PLUGIN = {"gitstate": "roadgit"}

# The shape guards name no word. Each flags a shape (a slash command, an environment variable, a
# git config key, an address, a path), and what may fill it comes from this tree or from the
# public names listed here, each with the reason it is named.
OTHER_NAMESPACES = {
    "codex": "the Codex companion plugin a lead can hand work to",
    "notes": "the example memory command in the settings tests",
}
BUILTIN_COMMANDS = {"clear"}  # Claude Code's own commands that the documents name
NAMESPACED_RX = re.compile(r"(?<![\w./~-])/([a-z][a-z0-9-]*):([a-z][a-z0-9-]*)?")
BARE_COMMAND_RX = re.compile(r"`/([a-z][a-z0-9-]*)(?=[` ])")
ENV_RX = [re.compile(p) for p in (
    r"\$\{?([A-Z][A-Z0-9_]*)(?![a-z])",                             # a dollar variable, braced or not
    r"%([A-Z][A-Z0-9_]+)%",                                          # a cmd.exe variable
    r"\b(?:environ|env)(?:\.get|\.pop|\.setdefault)?\(?\[?\s*[\"']([A-Z][A-Z0-9_]+)[\"']",
    r"\b(?:getenv|setenv|delenv)\(\s*[\"']([A-Z][A-Z0-9_]+)[\"']",
    r"(?<![\w.$-])([A-Z][A-Z0-9]*_[A-Z0-9_]+)=(?!=)",                 # an assignment before a command
)]
# the variables the plugins define or read, the ones the system and git define, and the
# placeholders the examples and fixtures use (`MEMORY_COMMAND_ENV` is the Python constant that
# holds a variable's name, interpolated into a shell line)
ENV_OK = {"HOME", "USERPROFILE", "PATH", "TMPDIR", "TMP", "TEMP", "DISPLAY", "WAYLAND_DISPLAY",
          "MSYS_NO_PATHCONV", "MSYS2_ARG_CONV_EXCL", "PYTHONIOENCODING", "PYTHONDONTWRITEBYTECODE", "ARGUMENTS", "CLAUDE_CONFIG_DIR",
          "API_KEY", "API_KEY_2", "DB_URL", "MEMORY_COMMAND_ENV", "LC_TIME"}
ENV_OK_PREFIXES = ("CLAUDE_PLUGIN", "CLAUDE_CODE_", "ROADMAP_", "ROADWIKI_", "GITSTATE_", "GIT_", "FAKE_")
# `git config [options] <key>` in text, and `"config", [options], "<key>"` in an argument list
GIT_CONFIG_RX = re.compile(r"git config((?:\s+(?:-{1,2}[\w-]+|\"[^\"]*\"|<[^>]*>|[^\s`\"']+))*)")
GIT_CONFIG_LIST_RX = re.compile(r"[\"']config[\"'],\s*(?:[\"']-{1,2}[\w-]+[\"'],\s*)*[\"']([A-Za-z][\w-]*\.[\w.-]+)[\"']")
CONFIG_KEY_RX = re.compile(r"[A-Za-z][\w-]*\.[A-Za-z][\w-]*")
CONFIG_OK = {"roadmap.trunk", "roadmap.open", "user.name", "user.email", "core.longpaths", "core.autocrlf",
             "commit.gpgsign", "tag.gpgsign", "init.defaultbranch", "core.attributesfile"}
EMAIL_RX = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
EMAIL_OK = ("git@github.com",)
# a dotted version pinned after an at sign: the personal-detail scan reads it as an address
VERSION_AT_RX = re.compile(r"@v?\d+(?:\.\d+)+")
# a user path with a concrete name; `<home>`, `~`, `$HOME`, `%USERPROFILE%`, `{user}` are fine
PLACEHOLDER = r"(?![<$%{~*])"
USER_PATH_RX = [
    re.compile(r"[A-Za-z]:(?:\\{1,2}|/)Users(?:\\{1,2}|/)" + PLACEHOLDER + r"([^\\/\s\"'`]+)"),
    re.compile(r"/Users/" + PLACEHOLDER + r"([^/\s\"'`]+)/"),
    re.compile(r"/home/" + PLACEHOLDER + r"([^/\s\"'`]+)/"),
]
# a drive letter, a colon, then a slash or backslash; a `\n` after a one-letter name is an escape
DRIVE_RX = re.compile(r"(?<![\w\\])([A-Za-z]):(?:\\{1,2}|/)(?![nrt]\b)(?=[\w.~ -])")
# Test fixtures may hold paths on the system drive `C:` and user paths whose name is one letter
# (`/Users/a`); another drive needs its file listed here, with the reason.
TEST_DRIVES_ALLOWED: Dict[str, Tuple[str, ...]] = {
    "plugins/roadmap/tests/test_doctor.py": ("G",),  # the usual Google Drive letter: a synced folder
}

PLUGIN_VAR_RX = re.compile(r"\$\{?CLAUDE_PLUGIN_(?:ROOT|DATA)\b")
FENCE_RX = re.compile(r"^\s*(```|~~~)")
# a code span opens and closes with backtick runs of the same length (CommonMark)
SPAN_RX = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)", re.S)
SEGMENT_SPLIT = re.compile(r"\s*(&&|\|\||;|\|)\s*")
ENV_PREFIX = re.compile(r"^(?:[A-Za-z_][A-Za-z0-9_]*=\S*\s+)+")


# --------------------------------------------------------------------------- walking

def rel(path: Path) -> str:
    return path.relative_to(REPO).as_posix()


def shipped_files(with_tests: bool = False) -> Iterator[Path]:
    """Every file that ships, caches skipped; `tests/` folders skipped too unless `with_tests`."""
    skip = SKIP_DIRS - {"tests"} if with_tests else SKIP_DIRS
    for name in SCAN_FILES:
        if (REPO / name).is_file():
            yield REPO / name
    for name in SCAN_DIRS:
        top = REPO / name
        if not top.is_dir():
            continue
        for path in sorted(top.rglob("*")):
            parts = path.relative_to(REPO).parts
            if path.is_file() and not skip.intersection(parts) and path.suffix != ".pyc":
                yield path


def shipped_text(with_tests: bool = False) -> Iterator[Tuple[Path, str]]:
    for path in shipped_files(with_tests):
        try:
            yield path, path.read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            continue


def plugin_dirs() -> List[Path]:
    return sorted(p for p in PLUGINS.iterdir() if (p / ".claude-plugin" / "plugin.json").is_file())


def skill_files() -> List[Path]:
    return sorted(PLUGINS.glob("*/skills/*/SKILL.md"))


def shipped_python() -> List[Path]:
    files: Set[Path] = set()
    for pattern in ("*/scripts/**/*.py", "*/hooks/*.py", "*/templates/**/*.py"):
        files.update(p for p in PLUGINS.glob(pattern) if not SKIP_DIRS.intersection(p.parts))
    return sorted(files)


# --------------------------------------------------------------------------- code in documents

def markdown_code(text: str) -> Iterator[Tuple[int, str]]:
    """(line, code) for each line of a fenced block and each inline code span outside one."""
    lines = text.splitlines()
    fenced = False
    para: List[Tuple[int, str]] = []

    def spans(block: List[Tuple[int, str]]) -> Iterator[Tuple[int, str]]:
        if not block:
            return
        joined = "\n".join(ln for _, ln in block)
        for m in SPAN_RX.finditer(joined):
            yield block[0][0] + joined.count("\n", 0, m.start()), m.group(2).strip()

    for i, line in enumerate(lines, 1):
        if FENCE_RX.match(line):
            yield from spans(para)
            para = []
            fenced = not fenced
            continue
        if fenced:
            yield i, line.strip()
        elif line.strip():
            para.append((i, line))
        else:
            yield from spans(para)
            para = []
    yield from spans(para)


def python_code(text: str) -> Iterator[Tuple[int, str]]:
    """(line, code) for each inline code span inside a string literal or docstring."""
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            for m in SPAN_RX.finditer(node.value):
                yield node.lineno + node.value.count("\n", 0, m.start()), m.group(2).strip()


def json_commands(text: str) -> Iterator[Tuple[int, str]]:
    """(0, command) for each hook command, its exec-form args appended."""
    def walk(obj: object) -> Iterator[str]:
        if isinstance(obj, dict):
            cmd = obj.get("command")
            if isinstance(cmd, str):
                args = obj.get("args")
                yield " ".join([cmd] + [str(a) for a in args]) if isinstance(args, list) else cmd
            for value in obj.values():
                yield from walk(value)
        elif isinstance(obj, list):
            for value in obj:
                yield from walk(value)
    for cmd in walk(json.loads(text)):
        yield 0, cmd


def code_of(path: Path, text: str) -> Iterator[Tuple[int, str]]:
    if path.suffix == ".md":
        yield from markdown_code(text)
    elif path.suffix == ".py":
        yield from python_code(text)
    elif path.suffix == ".json":
        yield from json_commands(text)


def segments(command: str) -> List[Tuple[str, str]]:
    """(operator before it, segment) for each command of a `&&`/`||`/`;`/`|` chain."""
    parts = SEGMENT_SPLIT.split(command.strip())
    out = [("", parts[0])]
    for i in range(1, len(parts) - 1, 2):
        out.append((parts[i], parts[i + 1]))
    return [(op, ENV_PREFIX.sub("", seg.lstrip("$ ").strip())) for op, seg in out]


# --------------------------------------------------------------------------- the guards

def test_plugin_root_always_quoted() -> None:
    """Every plugin-root or plugin-data variable in a command sits right after a double quote,
    so a home folder with a space still runs: in documents, each one inside a fenced block or
    inline code; in manifests, hooks and scripts, every one."""
    bad: List[str] = []
    for path, text in shipped_text():
        if path.suffix == ".md":
            chunks = [(n, code) for n, code in markdown_code(text)]
        else:
            chunks = list(enumerate(text.splitlines(), 1))
        for n, chunk in chunks:
            for m in PLUGIN_VAR_RX.finditer(chunk):
                if m.start() == 0 or chunk[m.start() - 1] != '"':
                    bad.append(f"{rel(path)}:{n}: {chunk.strip()[:100]}")
    assert not bad, "unquoted plugin variable:\n" + "\n".join(bad)


def test_interpreter_line_in_every_skill() -> None:
    """The interpreter sentence, once in each SKILL.md of every plugin. A copy inside a fenced
    block is a quoted payload for another file (roadwiki init quotes the CLAUDE.md block that
    wiki_init.py writes), not the skill's own line, so only lines outside fences count."""
    skills = skill_files()
    covered = {p.relative_to(PLUGINS).parts[0] for p in skills}
    assert covered == {p.name for p in plugin_dirs()}, "a plugin has no skill to check"
    bad: List[str] = []
    for path in skills:
        fenced = False
        count = 0
        for line in path.read_text(encoding="utf-8").splitlines():
            if FENCE_RX.match(line):
                fenced = not fenced
            elif not fenced:
                count += line.count(INTERPRETER)
        if count != 1:
            bad.append(f"{rel(path)}: {count} times")
    assert not bad, "the interpreter line must appear exactly once:\n" + "\n".join(bad)


def test_no_bare_python_command() -> None:
    """No command starts with `python ` (only `python3 `), in a fenced block, inline code, a
    script's string literal or a hook entry. The one `python` that stays is the fallback after
    `python3 ... ||`. CI workflow files are not checked: setup-python provides `python`.
    Each allowance in BARE_PYTHON_ALLOWED must still match, so a fixed line takes its exception
    with it."""
    bad: List[str] = []
    used: Set[Tuple[str, str]] = set()
    for path, text in shipped_text():
        name = rel(path)
        allowed = BARE_PYTHON_ALLOWED.get(name, ())
        for n, code in code_of(path, text):
            parts = segments(code)
            for k, (op, seg) in enumerate(parts):
                if not seg.startswith("python "):
                    continue
                if op == "||" and parts[k - 1][1].startswith("python3 "):
                    continue
                hit = next((p for p in allowed if seg.startswith(p)), None)
                if hit is not None:
                    used.add((name, hit))
                    continue
                bad.append(f"{name}:{n}: {seg[:100]}")
    unused = [f"{name}: {p}" for name, prefixes in BARE_PYTHON_ALLOWED.items() for p in prefixes
              if (name, p) not in used]
    assert not bad, "command starts with bare `python ` (use `python3 `):\n" + "\n".join(bad)
    assert not unused, "remove these allowances, nothing needs them:\n" + "\n".join(unused)


def personal_hits(name: str, line: str, under_tests: bool) -> List[str]:
    """Shapes of a personal detail on one line: an address outside example.com, a version after
    an at sign, a user path with a real name, a drive path (in tests: off the system drive)."""
    hits: List[str] = []
    for m in EMAIL_RX.finditer(line):
        addr = m.group(0)
        if addr.split("@", 1)[1] != "example.com" and addr not in EMAIL_OK:
            hits.append("email address @" + addr.split("@", 1)[1])
    hits.extend("version after @: " + m.group(0) for m in VERSION_AT_RX.finditer(line))
    for rx in USER_PATH_RX:
        hits.extend("user path " + m.group(0) for m in rx.finditer(line)
                    if not (under_tests and len(m.group(1)) == 1))
    allowed = ("C", "c") + TEST_DRIVES_ALLOWED.get(name, ()) if under_tests else ()
    hits.extend(f"drive path {m.group(1)}:" for m in DRIVE_RX.finditer(line) if m.group(1) not in allowed)
    return hits


def test_global_forbidden_list() -> None:
    """Nothing personal ships, tests included: no email address outside example.com, no
    version pinned after an at sign, no user path with a real name, no drive path."""
    bad: List[str] = []
    for path, text in shipped_text(with_tests=True):
        name = rel(path)
        under_tests = "tests" in path.relative_to(REPO).parts
        for n, line in enumerate(text.splitlines(), 1):
            bad.extend(f"{name}:{n}: {hit}" for hit in personal_hits(name, line, under_tests))
    used = {name for name in TEST_DRIVES_ALLOWED
            if any(m.group(1) in TEST_DRIVES_ALLOWED[name] for m in DRIVE_RX.finditer(
                (REPO / name).read_text(encoding="utf-8")))}
    assert not bad, "personal detail in shipped files:\n" + "\n".join(bad)
    assert used == set(TEST_DRIVES_ALLOWED), "remove these allowances, nothing needs them: " + repr(
        sorted(set(TEST_DRIVES_ALLOWED) - used))


def unknown_names(line: str, plugins: Dict[str, Set[str]]) -> List[str]:
    """Names on one line that neither this tree nor the public lists above account for."""
    hits: List[str] = []
    for m in NAMESPACED_RX.finditer(line):
        ns, skill = m.groups()
        if ns in plugins:
            if skill and skill not in plugins[ns]:
                hits.append(f"no skill /{ns}:{skill}")
        elif ns not in OTHER_NAMESPACES:
            hits.append(f"unknown command namespace /{ns}:")
    for m in BARE_COMMAND_RX.finditer(line):
        cmd = m.group(1)
        if cmd not in BUILTIN_COMMANDS and cmd not in plugins.get(cmd, set()):
            hits.append(f"unknown command /{cmd}")
    for rx in ENV_RX:
        for m in rx.finditer(line):
            var = m.group(1)
            if var not in ENV_OK and not var.startswith(ENV_OK_PREFIXES):
                hits.append(f"unknown environment variable {var}")
    keys = [m.group(1) for m in GIT_CONFIG_LIST_RX.finditer(line)]
    for m in GIT_CONFIG_RX.finditer(line):
        words = m.group(1).split()
        i = 0
        while i < len(words) and words[i].startswith("-"):
            i += 2 if words[i] in ("--file", "-f") else 1
        key = CONFIG_KEY_RX.match(words[i].strip("`\"'")) if i < len(words) else None
        if key:
            keys.append(key.group(0))
    hits.extend(f"unknown git config key {k}" for k in keys if k.lower() not in CONFIG_OK)
    if re.search(re.escape(MARKET) + r"\.[a-z]", line):
        hits.append("the marketplace name used as a config namespace")
    return hits


def test_no_unknown_commands_variables_or_config_keys() -> None:
    """Every slash command names a skill of this tree or a listed public namespace, every
    environment variable is one the plugins use or a shell has, and every git config key is
    `roadmap.*` or git's own: tests included, since a fixture can carry a name in."""
    plugins = {p.name: {s.name for s in (p / "skills").iterdir() if s.is_dir()} for p in plugin_dirs()}
    bad: List[str] = []
    for path, text in shipped_text(with_tests=True):
        for n, line in enumerate(text.splitlines(), 1):
            bad.extend(f"{rel(path)}:{n}: {hit}" for hit in unknown_names(line, plugins))
    assert not bad, "not a name this tree accounts for:\n" + "\n".join(bad)


def test_no_version_or_email_in_manifests() -> None:
    """Commits drive updates, so no manifest has a version; the only author is the organisation."""
    manifests = [REPO / ".claude-plugin" / "marketplace.json"]
    manifests += [p / ".claude-plugin" / "plugin.json" for p in plugin_dirs()]
    assert len(manifests) == 5, [rel(p) for p in manifests]

    def keys(obj: object) -> Iterator[str]:
        if isinstance(obj, dict):
            for k, v in obj.items():
                yield k
                yield from keys(v)
        elif isinstance(obj, list):
            for v in obj:
                yield from keys(v)

    bad: List[str] = []
    for path in manifests:
        text = path.read_text(encoding="utf-8")
        data = json.loads(text)
        bad.extend(f"{rel(path)}: key {k!r}" for k in keys(data) if k in ("version", "email"))
        bad.extend(f"{rel(path)}: address {m.group(0)}" for m in EMAIL_RX.finditer(text))
        if path.name == "plugin.json" and data.get("author") != {"name": OWNER}:
            bad.append(f"{rel(path)}: author is {data.get('author')!r}")
    assert MARKETPLACE["owner"] == {"name": OWNER}
    assert not bad, "\n".join(bad)


def test_owner_name_only_in_manifests_licence_and_readme() -> None:
    """The organisation name, in any case, appears only in the five manifests, the licence, the
    README and each plugin's own README (the install line and the link to the guide), tests
    included: every other file reads it from marketplace.json."""
    manifests = {".claude-plugin/marketplace.json"}
    manifests.update(rel(p / ".claude-plugin" / "plugin.json") for p in plugin_dirs())
    allowed = manifests | {"LICENSE", "README.md"} | {rel(p / "README.md") for p in plugin_dirs()}
    owner = OWNER.lower()
    found: Set[str] = set()
    for path, text in shipped_text(with_tests=True):
        if owner in rel(path).lower() or owner in text.lower():
            found.add(rel(path))
    assert not found - allowed, "the organisation name outside the manifests, licence and README: " + repr(
        sorted(found - allowed))
    assert len(manifests) == 5 and manifests <= found, "manifests without the organisation name: " + repr(
        sorted(manifests - found))


def synced_folder_hits(line: str) -> List[str]:
    """`Dropbox` on a line that does not also name iCloud and OneDrive: a path into a synced
    folder rather than the list of the synced folders a skill warns about."""
    if "Dropbox" in line and not ("iCloud" in line and "OneDrive" in line):
        return ["Dropbox outside the list of synced folders"]
    return []


def test_synced_folder_rule_flags_a_path() -> None:
    assert synced_folder_hits("cd ~/Dropbox/x")
    assert synced_folder_hits("Keep it outside Dropbox.")
    assert not synced_folder_hits("a synced folder (Dropbox, iCloud, OneDrive)")
    assert not synced_folder_hits("a path under ~/code")


def test_dropbox_only_beside_icloud_and_onedrive() -> None:
    """Outside `tests/`, Dropbox is named only beside iCloud and OneDrive, in the list of synced
    folders a worktree must stay out of: never as a path or a folder of its own."""
    bad: List[str] = []
    for path, text in shipped_text():
        for n, line in enumerate(text.splitlines(), 1):
            bad.extend(f"{rel(path)}:{n}: {hit}" for hit in synced_folder_hits(line))
    assert not bad, "\n".join(bad)


def test_readme_shape() -> None:
    """The README a stranger reads once: the three install lines, `/roadmap:intake` as the one
    command to remember and `/roadmap:next` for when lost, what is needed, and short."""
    text = (REPO / "README.md").read_text(encoding="utf-8")
    lines = [ln.rstrip() for ln in text.splitlines()]
    install = (
        f"1. `claude plugin marketplace add {OWNER}/{REPO_NAME}`",
        f"2. `claude plugin install roadmap@{MARKET}` (brings `roadgit`, `roadwiki`, `contract`)",
        "3. `/roadmap:install`",
    )
    for line in install:
        assert line in lines, f"README lacks the install line: {line}"
    for phrase in ("The one command to remember is `/roadmap:intake`.", "## How to use it", "/roadmap:next",
                   "GitHub repositories only", "Git for Windows", "--permission-mode bypassPermissions",
                   "Codex reviews plans, not the finished code."):
        assert phrase in text, f"README lacks: {phrase}"
    assert len(lines) < 130, f"README has {len(lines)} lines"
    assert len(text.split()) < 2500, f"README has {len(text.split())} words"


def test_readme_facts_match_the_plugin() -> None:
    """Four facts the README states hold for the plugin as it is: the install's options line names no count
    (plugin.json holds the options, and `/roadmap:install` names each), the Claude Code minimum is the doctor's,
    bypass mode runs commands on the machine (not only in the repository), and a repository whose pull requests run no
    checks merges a slice on its lead's own test run (the run's CI rule)."""
    text = (REPO / "README.md").read_text(encoding="utf-8")
    options = next(line for line in text.splitlines() if line.startswith("The second line may say that"))
    assert options.startswith("The second line may say that some options are not set yet."), options
    assert not re.search(r"\b(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten) options\b", options), options
    plugin = json.loads((PLUGINS / "roadmap" / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    install = (PLUGINS / "roadmap" / "skills" / "install" / "SKILL.md").read_text(encoding="utf-8")
    assert plugin["userConfig"] and all(key in install for key in plugin["userConfig"]), sorted(plugin["userConfig"])
    doctor = (PLUGINS / "roadmap" / "scripts" / "doctor.py").read_text(encoding="utf-8")
    need = re.search(r'^MIN_CLAUDE_VERSION = "(\d+(?:\.\d+)+)"$', doctor, re.M)
    assert need, "doctor.py has no MIN_CLAUDE_VERSION"
    assert f"- Claude Code {need.group(1)} or newer, git," in text, need.group(1)
    body = flat(text)
    assert "In that mode agents run commands on your machine without asking" in body
    assert "agents run commands in this repository without asking" not in body
    assert "on your machine without asking; use it only in a repository you trust." in body
    assert ("Without pull-request checks, a slice merges on its lead's own tests."
            in readme_section(text, "## What's built in"))


def readme_section(text: str, heading: str) -> str:
    """One `## ` section of the README, flattened to one line; empty when absent."""
    lines = text.splitlines()
    if heading not in lines:
        return ""
    start = lines.index(heading)
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    return " ".join(" ".join(lines[start:end]).split())


def test_readme_says_what_bounds_the_context() -> None:
    """A3: the README's guide says what bounds the orchestrator's context on a long run (a small core,
    the state on file, the window), how to change the window or switch the offer off (the option by its
    name, `off`, through `/roadmap:install`), which agents share the window, what a thrashing stop is and
    what to do, and that the starting context is mostly the user's own setup, which the plugin leaves."""
    text = (REPO / "README.md").read_text(encoding="utf-8")
    guide = readme_section(text, "## Long runs and the context window")
    assert guide, "the README has its guide to the context window"
    for phrase in (
        "the run skill is a short core, the rest is read only when its moment comes",
        "where the run stands lives in the roadmap's state file, so a compaction",
        "loses nothing",
        "`.claude/settings.local.json` in the folder the run works from, kept out of git",
        "A window you set yourself is left alone.",
        "run `/roadmap:install` again and name the compaction window",
        "the option `compact_window` takes a whole number of at least 100000, or `off`",
        "An agent the orchestrator starts on another model keeps its own window",
        "one on the session's model shares the orchestrator's window",
        "A lead started in its own worktree session is not touched.",
        '"Autocompact is thrashing"',
        "raise the window, or start the session with fewer tools and skills loaded, then type `/roadmap:run` again",
        "nothing is lost",
        "Most of a session's starting context is your own setup (tools, instruction files, skills),"
        " which roadmap does not touch.",
    ):
        assert phrase in guide, f"the README's guide lacks: {phrase}"
    assert guide.index("Autocompact is thrashing") < guide.index("raise the window"), "the stop, then what to do"
    # the guide stands where a reader looks for how to use a run, before the command table
    assert text.index("## Long runs and the context window") < text.index("## Commands")


def test_security_policy_ships_in_three_parts() -> None:
    """`.github/SECURITY.md` ships: a private report through the Security tab, what roadmap trusts (the repository
    under bypassPermissions, the state file and its setup commands, a contract's checks, Codex, the board), and what
    to send. It names no person and no address; the organisation-name guard keeps the owner's name out."""
    path = REPO / ".github" / "SECURITY.md"
    assert path.is_file() and path in set(shipped_files())
    text = path.read_text(encoding="utf-8")
    headings = [line for line in text.splitlines() if line.startswith("## ")]
    assert headings == ["## Reporting a vulnerability", "## What roadmap trusts", "## What to send"], headings
    body = flat(text)
    for phrase in (
        'open the Security tab of this repository and choose "Report a vulnerability"',
        "Do not open a public issue for it.", "A fix comes in the next release.",
        "Only the latest release is supported",
        "Under `bypassPermissions`, the agents a run starts run commands on your machine without asking.",
        "The roadmap's state file under `docs/roadmap/`, and the setup commands it holds",
        "A `contract.md`: its checks are commands the contract tool runs.",
        "go to OpenAI through your own Codex setup",
        "It listens on 127.0.0.1 only, serves read-only pages and has no password, so another user of the same"
        " machine can read it.",
    ):
        assert phrase in body, phrase
    assert not EMAIL_RX.search(text)


README_IMAGE_RX = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)\)")
README_COMMAND_RX = re.compile(r"(?<![\w./~-])/(roadmap|roadgit|roadwiki)(?::([a-z][a-z0-9-]*|\*))?")


def test_readme_images_ship_with_it() -> None:
    """Every image the README shows is a relative link, with alt text, to a file in a folder
    that ships (the export copies `.github`, never `docs`)."""
    text = (REPO / "README.md").read_text(encoding="utf-8")
    images = README_IMAGE_RX.findall(text)
    assert images, "the README shows the board"
    for alt, target in images:
        assert alt.strip(), f"no alt text for {target}"
        assert "://" not in target and not target.startswith("/"), f"not a relative link: {target}"
        assert (REPO / target).is_file(), f"the README links a missing image: {target}"
        assert target.split("/", 1)[0] in SCAN_DIRS, f"the image is in a folder that does not ship: {target}"


def test_readme_names_only_real_commands() -> None:
    """Every `/roadmap:`, `/roadgit` and `/roadwiki:` command the README names is a skill of
    this tree (`/roadwiki:*` stands for the plugin's skills)."""
    text = (REPO / "README.md").read_text(encoding="utf-8")
    found = README_COMMAND_RX.findall(text)
    assert {plugin for plugin, _ in found} == {"roadmap", "roadgit", "roadwiki"}
    missing = []
    for plugin, skill in found:
        name = skill or plugin
        if name != "*" and not (PLUGINS / plugin / "skills" / name / "SKILL.md").is_file():
            missing.append(f"/{plugin}" + (f":{skill}" if skill else ""))
    assert not missing, "the README names commands that are not skills: " + repr(sorted(set(missing)))


def test_readme_promise_holds_for_both_trunks() -> None:
    """main is reached without a question when main itself is the trunk: the README says so,
    and its command table names every command /roadmap:next can print (setup among them)."""
    text = (REPO / "README.md").read_text(encoding="utf-8")
    assert "before anything reaches main" not in text
    assert "roadmap asks you every time before it releases that trunk to main" in text
    assert "when you build on main itself, each slice merges into main as it finishes" in text
    table = [line for line in text.splitlines() if line.startswith("| ")]
    for command in ("/roadmap:install", "/roadmap:intake", "/roadmap:setup", "/roadmap:run", "/roadmap:status",
                    "/roadmap:tune", "/roadmap:done", "/roadmap:next"):
        assert any(f"`{command}`" in line for line in table), command


# a PR body, commit or tag message passed inline: `--body "..."`, `--message "..."`, or a
# `-m "<...>"` whose placeholder is repository text (subjects, a summary, a body)
INLINE_REPO_TEXT_RX = re.compile(r"""--body\s+["']|--message\s+["']|-m\s+"<[^"]*(?:subject|summary|body)""")
NEVER_QUOTED = "is never put inside a quoted shell argument"


def flat(text: str) -> str:
    return " ".join(text.split())


def test_repository_text_goes_through_a_file() -> None:
    """Commit subjects and PR text inside a double-quoted argument run their backticks and
    `$(...)`: every document passes them as a file (`--body-file`, `-F`) and says why."""
    bad: List[str] = []
    for path, text in shipped_text():
        if path.suffix != ".md":
            continue
        for n, chunk in markdown_code(text):
            if INLINE_REPO_TEXT_RX.search(chunk):
                bad.append(f"{rel(path)}:{n}: {chunk.strip()[:100]}")
    assert not bad, "repository text inside a quoted argument:\n" + "\n".join(bad)
    for name in ("roadmap/skills/done/SKILL.md", "roadmap/references/run-wave.md", "roadmap/references/lead-kickoff.md",
                 "roadgit/skills/release/SKILL.md", "roadgit/skills/roadgit/SKILL.md"):
        text = (PLUGINS / name).read_text(encoding="utf-8")
        assert "--body-file" in text and NEVER_QUOTED in flat(text), name
    vtag = (PLUGINS / "roadgit" / "skills" / "vtag" / "SKILL.md").read_text(encoding="utf-8")
    assert 'git tag -a V1.4 -F "<scratchpad>/tag-message.md"' in vtag and NEVER_QUOTED in flat(vtag)
    for name in ("roadmap/references/rules.md", "roadmap/references/git-rules.md"):
        text = flat((PLUGINS / name).read_text(encoding="utf-8"))
        assert NEVER_QUOTED in text and "--body-file" in text and "outside the repository" in text, name


# a path placeholder right after cd, git -C or git worktree add|remove, bare: `<home>`, `$worktree`
UNQUOTED_PATH_RX = re.compile(r"(?<![\w-])cd [<$]|git -C [<$]|git worktree (?:add|remove) [<$]|--wiki \$")
# (file, exact code span) pairs allowed to stay unquoted; each is excused once, so a second
# occurrence of the same span, or any other unquoted placeholder in the same file, still fails.
UNQUOTED_PATH_ALLOWED = {
    # The contract skill's "Inside a roadmap slice" section is a word-for-word copy of its
    # source, so it keeps the source's spelling.
    ("plugins/contract/skills/contract/SKILL.md", "git -C <worktree> rev-parse --git-path info/exclude"),
}


def test_path_placeholders_are_quoted_in_commands() -> None:
    """A home folder can hold a space: every path placeholder a document puts in a command sits
    inside double quotes, and the rules say so."""
    bad: List[str] = []
    used: Set[Tuple[str, str]] = set()
    for path, text in shipped_text():
        if path.suffix != ".md":
            continue
        for n, chunk in markdown_code(text):
            if UNQUOTED_PATH_RX.search(chunk):
                key = (rel(path), chunk.strip())
                if key in UNQUOTED_PATH_ALLOWED and key not in used:
                    used.add(key)
                    continue
                bad.append(f"{rel(path)}:{n}: {chunk.strip()[:100]}")
    assert not bad, "unquoted path placeholder:\n" + "\n".join(bad)
    stale = sorted(UNQUOTED_PATH_ALLOWED - used)
    assert not stale, "UNQUOTED_PATH_ALLOWED entry no longer found; remove it: " + repr(stale)
    for name in ("roadmap/references/rules.md", "roadmap/references/git-rules.md", "roadgit/skills/roadgit/SKILL.md"):
        text = flat((PLUGINS / name).read_text(encoding="utf-8"))
        assert "Every path in a command goes inside double quotes" in text and "can hold a space" in text, name


def imported_names(tree: ast.AST) -> Iterator[Tuple[int, str]]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom):
            yield node.lineno, ("." * node.level) + (node.module or "").split(".")[0]
        elif (isinstance(node, ast.Call) and isinstance(node.func, (ast.Attribute, ast.Name))
              and getattr(node.func, "attr", getattr(node.func, "id", "")) in ("import_module", "__import__")
              and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
            yield node.lineno, node.args[0].value.split(".")[0]


def test_stdlib_only() -> None:
    """Shipped Python imports only the standard library, its own plugin's modules, and gitstate
    through plugin_root. Users never run `pip install`."""
    if sys.version_info >= (3, 10):
        assert STDLIB_USED <= set(sys.stdlib_module_names), STDLIB_USED - set(sys.stdlib_module_names)
    files = shipped_python()
    assert files, "no shipped Python found"
    bad: List[str] = []
    for path in files:
        plugin = PLUGINS / path.relative_to(PLUGINS).parts[0]
        own = {p.stem for p in path.parent.glob("*.py")}
        for sub in ("scripts", "hooks"):
            own.update(p.stem for p in (plugin / sub).glob("*.py"))
        text = path.read_text(encoding="utf-8")
        for lineno, name in imported_names(ast.parse(text)):
            if name in STDLIB_USED or name in own:
                continue
            other = CROSS_PLUGIN.get(name)
            if (other and (f'plugin_root("{other}")' in text or f'plugin_path("{other}",' in text)
                    and (PLUGINS / other / "scripts" / f"{name}.py").is_file()):
                continue
            bad.append(f"{rel(path)}:{lineno}: import {name}")
    assert not bad, ("not standard library or the plugin's own module (if it is standard library, "
                     "add it to STDLIB_USED):\n" + "\n".join(bad))


# a top-level frontmatter line: `key: value`
FRONTMATTER_LINE_RX = re.compile(r"^([A-Za-z][\w-]*):[ \t]*(.*)$")


def test_frontmatter_values_are_plain_yaml_scalars() -> None:
    """Claude Code reads frontmatter as YAML and drops every field of a block it cannot parse;
    an unquoted value holding `: ` or ` #` breaks a plain scalar. The other tests read
    frontmatter line by line, so only this guard sees it."""
    files = sorted(PLUGINS.glob("*/skills/*/SKILL.md")) + sorted(PLUGINS.glob("*/agents/*.md"))
    assert files
    bad: List[str] = []
    for path in files:
        text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
        assert text.startswith("---\n"), f"{rel(path)}: no frontmatter"
        for line in text.split("---\n", 2)[1].splitlines():
            match = FRONTMATTER_LINE_RX.match(line)
            if not match:
                continue
            key, value = match.group(1), match.group(2).rstrip()
            if not value or value[0] in "\"'|>":
                continue
            if ": " in value or " #" in value or value.endswith(":"):
                bad.append(f"{rel(path)}: {key}")
    assert not bad, "unquoted frontmatter value holds ': ' or ' #' (reword it or quote it):\n" + "\n".join(bad)


# --------------------------------------------------------------------------- the Python 3.9 floor

# A call that a newer Python added a keyword to: callee name -> {keyword: what to use instead}.
PY39_CALLS: Dict[str, Dict[str, str]] = {
    "write_text": {"newline": 'write_bytes(text.encode("utf-8")) (newline= is 3.10+)'},
    "read_text": {"newline": "3.13+, read_bytes().decode() instead"},
    "TemporaryDirectory": {
        "ignore_cleanup_errors": "tempfile.mkdtemp() then shutil.rmtree(path, ignore_errors=True) (3.10+)",
        "delete": "3.12+, clean up by hand",
    },
    "zip": {"strict": "compare the lengths first (3.10+)"},
    "dataclass": {"slots": "3.10+, drop the option", "kw_only": "3.10+, drop the option"},
    "rmtree": {"onexc": "onerror= below 3.12; gate it on sys.version_info as RMTREE_HAS_ONEXC does"},
}
# Names the typing module gained after 3.9: importing one fails at load on 3.9.
PY39_MISSING_TYPING = frozenset({
    "TypeAlias", "ParamSpec", "ParamSpecArgs", "ParamSpecKwargs", "Concatenate", "TypeGuard",
    "is_typeddict", "Self", "LiteralString", "Never", "assert_never", "assert_type", "reveal_type",
    "TypeVarTuple", "Unpack", "Required", "NotRequired", "dataclass_transform", "get_overloads",
    "clear_overloads", "override", "TypeAliasType",
})
# Calls from PY39_CALLS that are used on purpose: path relative to PLUGINS -> the call names that
# are version-gated in that file.
# - roadmap_state.py calls shutil.rmtree(onexc=) only when RMTREE_HAS_ONEXC (Python 3.12+) is
#   true, and passes onerror= on older Pythons.
PY39_GATED: Dict[str, Tuple[str, ...]] = {
    "roadmap/scripts/roadmap_state.py": ("rmtree",),
}


def annotation_nodes(tree: ast.AST) -> Iterator[ast.expr]:
    """Every annotation Python evaluates at load without `from __future__ import annotations`:
    argument and return annotations, and annotated assignments outside a function body (Python
    never evaluates a local variable's annotation)."""
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            a = node.args
            for arg in a.posonlyargs + a.args + a.kwonlyargs + [a.vararg, a.kwarg]:
                if arg is not None and arg.annotation is not None:
                    yield arg.annotation
            if node.returns is not None:
                yield node.returns
    todo: List[ast.AST] = [tree]
    while todo:
        for child in ast.iter_child_nodes(todo.pop()):
            if isinstance(child, ast.AnnAssign):
                yield child.annotation
            elif not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                todo.append(child)


def python39_hits(root: Path) -> List[str]:
    """Every use under `root` that Python 3.9 cannot run, as `path:line: what, use instead`
    (path relative to `root`). Reads the syntax tree only, so a comment or docstring that names
    a call is not a hit."""
    hits: List[str] = []
    for path in sorted(root.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        name = path.relative_to(root).as_posix()
        try:
            tree = ast.parse(path.read_bytes().decode("utf-8"), feature_version=(3, 9))
        except SyntaxError as e:
            hits.append(f"{name}:{e.lineno or 0}: syntax Python 3.9 cannot parse (match, except*, "
                        f"type statements, type parameters): {e.msg}")
            continue
        future = any(isinstance(n, ast.ImportFrom) and n.module == "__future__"
                     and any(a.name == "annotations" for a in n.names) for n in ast.walk(tree))
        if not future:
            for ann in annotation_nodes(tree):
                for n in ast.walk(ann):
                    if isinstance(n, ast.BinOp) and isinstance(n.op, ast.BitOr):
                        hits.append(f"{name}:{n.lineno}: X | Y annotation is evaluated at load on 3.9, "
                                    "add 'from __future__ import annotations' or use Optional/Union")
        for n in ast.walk(tree):
            if isinstance(n, ast.Call):
                callee = n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")
                for kw in n.keywords:
                    hint = PY39_CALLS.get(callee, {}).get(kw.arg or "")
                    if hint:
                        hits.append(f"{name}:{n.lineno}: {callee}({kw.arg}=), {hint}")
            elif isinstance(n, ast.Import) and any(a.name.split(".")[0] == "tomllib" for a in n.names):
                hits.append(f"{name}:{n.lineno}: import tomllib, tomllib is 3.11+")
            elif isinstance(n, ast.ImportFrom) and n.level == 0 and (n.module or "").split(".")[0] == "tomllib":
                hits.append(f"{name}:{n.lineno}: from tomllib import, tomllib is 3.11+")
            elif isinstance(n, ast.ImportFrom) and n.module == "typing":
                for a in n.names:
                    if a.name in PY39_MISSING_TYPING:
                        hits.append(f"{name}:{n.lineno}: typing.{a.name}, not in 3.9's typing "
                                    "(drop it, or name it only inside a string annotation)")
            elif (isinstance(n, ast.Attribute) and n.attr in PY39_MISSING_TYPING
                  and isinstance(n.value, ast.Name) and n.value.id == "typing"):
                hits.append(f"{name}:{n.lineno}: typing.{n.attr}, not in 3.9's typing "
                            "(drop it, or name it only inside a string annotation)")
    return hits


def test_plugin_python_runs_on_python39() -> None:
    """No file of any plugin (scripts, hooks, tests, fixtures) uses syntax or a call that Python
    3.9 lacks, which the plugins' floor requires. It does not catch every 3.10+ change (an f-string
    that reuses its quote parses on 3.12; `int | None` outside an annotation; a call under an alias), so the by-hand CI run on 3.9 stays the full check;
    `test_python39_floor` in roadgit covers gitstate.py only, this one covers every file."""
    bad: List[str] = []
    used: Set[Tuple[str, str]] = set()
    for hit in python39_hits(PLUGINS):
        name, _, rest = hit.partition(":")
        what = rest.split(": ", 1)[1]
        call = what.split("(", 1)[0]
        if call in PY39_GATED.get(name, ()) and what.startswith(call + "("):
            used.add((name, call))
            continue
        bad.append(hit)
    unused = [f"{name}: {call}" for name, calls in PY39_GATED.items() for call in calls
              if (name, call) not in used]
    assert not bad, ("Python 3.9 cannot run these (the plugins' floor; the local gate runs 3.12, so only a "
                     "by-hand CI run would see them):\n" + "\n".join(bad))
    assert not unused, "remove these allowances, nothing needs them: " + "; ".join(unused)


STATE_SCRIPT = PLUGINS / "roadmap" / "scripts" / "roadmap_state.py"
# options and refspecs that would rewrite or delete what origin holds
FORCING = ("--force", "-f", "--force-with-lease", "--force-if-includes", "--mirror", "--delete", "-d", "--prune")


def literal_prefix(node: ast.expr) -> str:
    """A string constant's text, or an f-string's text up to its first `{}`; empty for anything else."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr) and node.values:
        first = node.values[0]
        return first.value if isinstance(first, ast.Constant) and isinstance(first.value, str) else ""
    return ""


def git_word_lists(tree: ast.Module, verb: str) -> Iterator[Tuple[str, int, List[str]]]:
    """Every list, tuple or call's positional arguments holding the string `verb`, with the top-level
    function or class it sits in and each element's literal text (see `literal_prefix`)."""
    for top in tree.body:
        owner = getattr(top, "name", "<module>")
        for node in ast.walk(top):
            items = node.elts if isinstance(node, (ast.List, ast.Tuple)) else node.args if isinstance(node, ast.Call) else None
            if not items:
                continue
            words = [literal_prefix(item) for item in items]
            if any(isinstance(item, ast.Constant) and item.value == verb for item in items):
                yield owner, node.lineno, words


def test_the_state_script_forces_no_push_and_rebases_only_the_trunk() -> None:
    """No `git push` the state script builds carries a forcing option or a `+`/`:` refspec, and its only
    `rebase` is the trunk's replay: `_rebase_trunk` (the trunk's unpushed commits onto `origin/<trunk>`),
    called by `_replay` alone after it checked that home is on the trunk, and `_replay`'s abort."""
    text = STATE_SCRIPT.read_text(encoding="utf-8")
    tree = ast.parse(text)
    pushes = list(git_word_lists(tree, "push"))
    assert {"_push_trunk", "trunk_sync_fix"} <= {owner for owner, _, _ in pushes}, pushes
    bad = [f"line {line}: {words}" for _, line, words in pushes
           if any(word in FORCING or word.startswith(("+", ":", "--force")) for word in words)]
    assert not bad, "a forced push:\n" + "\n".join(bad)
    rebases = sorted((owner, words) for owner, _, words in git_word_lists(tree, "rebase"))
    assert rebases == [
        ("_continue_rebase", ["-c", "core.attributesFile=", "-c", "core.editor=true", "rebase", "--continue"]),
        ("_rebase_trunk", ["-c", "core.attributesFile=", "rebase", "--autostash", "origin/"]),
        ("_replay", ["rebase", "--abort"]),
    ], rebases
    functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    callers = {name for name, node in functions.items() for call in ast.walk(node)
               if isinstance(call, ast.Call) and getattr(call.func, "id", "") == "_rebase_trunk"}
    assert callers == {"_replay"}, callers
    continuers = {name for name, node in functions.items() for call in ast.walk(node)
                  if isinstance(call, ast.Call) and getattr(call.func, "id", "") == "_continue_rebase"}
    assert continuers == {"_replay"}, continuers
    replay = ast.get_source_segment(text, functions["_replay"]) or ""
    assert replay.index("gs.current_branch(root) != trunk") < replay.index("_rebase_trunk("), "home is on the trunk first"
    replayers = {name for name, node in functions.items() for call in ast.walk(node)
                 if isinstance(call, ast.Call) and getattr(call.func, "id", "") == "_replay"}
    assert replayers == {"trunk_push"}, replayers
