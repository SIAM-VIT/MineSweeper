import os
import stat
import sys
from pathlib import Path

import pytest

from app.ops.export import _open_private


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes only")
def test_export_file_is_readable_only_by_its_owner(tmp_path: Path) -> None:
    target = tmp_path / "backup.jsonl"
    with _open_private(target) as out:
        out.write("x\n")
    assert stat.S_IMODE(os.stat(target).st_mode) == 0o600


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes only")
def test_existing_loose_file_is_tightened(tmp_path: Path) -> None:
    target = tmp_path / "backup.jsonl"
    target.write_text("old", encoding="utf-8")
    os.chmod(target, 0o644)
    with _open_private(target) as out:
        out.write("new\n")
    assert stat.S_IMODE(os.stat(target).st_mode) == 0o600
    assert target.read_text(encoding="utf-8") == "new\n"
