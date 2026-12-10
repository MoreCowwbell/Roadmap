"""Files wiki_compile creates carry no execute bit: a raw note committed from macOS or Linux
lands as 100644, not 100755. Windows has no execute bit, so these run on CI's POSIX cells."""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN / "scripts"))

import wiki_compile as cc  # noqa: E402

pytestmark = pytest.mark.skipif(os.name == "nt", reason="Windows has no execute bit")


@pytest.fixture
def permissive_umask():
    old = os.umask(0o022)
    try:
        yield
    finally:
        os.umask(old)


def no_execute_bit(path: Path) -> bool:
    return stat.S_IMODE(path.stat().st_mode) & 0o111 == 0


def test_newnote_creates_a_non_executable_note(tmp_path: Path, permissive_umask: None) -> None:
    wiki = tmp_path / "wiki"
    (wiki / "templates").mkdir(parents=True)
    (wiki / "templates" / "raw-note.md").write_text("# YYYY-MM-DD <branch-or-slice> <slug>\n",
                                                    encoding="utf-8")
    first = cc.newnote(wiki, "feature/x", "mode")
    second = cc.newnote(wiki, "feature/x", "mode")  # the O_EXCL retry path, -2 suffix
    assert first != second
    for note in (first, second):
        assert no_execute_bit(note), oct(note.stat().st_mode)


def test_lock_file_is_not_executable(tmp_path: Path, permissive_umask: None) -> None:
    path = tmp_path / "wiki-compile.lock"
    assert cc._write_exclusive(path, "token 0\n")
    assert no_execute_bit(path), oct(path.stat().st_mode)
    assert not cc._write_exclusive(path, "other 0\n")
