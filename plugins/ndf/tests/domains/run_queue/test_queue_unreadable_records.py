"""現状固定（#8145）: リモートの ref に持つ巡回の記録と提案の台帳は、中身を読み取れなければ、どのコミットかを添えて止まる。"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import git_sandbox
import pytest
from ndf.adapters import git
from ndf.domains.queue import dependency_record, patrol_record, proposal_ledger
from ndf.domains.run import ref_notes


@pytest.mark.parametrize("message", ["見出しだけ", "見出し\n{", '見出し\n{"unknown": 1}', "見出し\n3"])
@pytest.mark.parametrize(
    ("ref", "read", "said"),
    [
        (dependency_record.REF, dependency_record.read_dependencies, "依存の巡回の記録"),
        (proposal_ledger.REF, proposal_ledger.read_ledger, "提案の台帳"),
        (f"{patrol_record.PREFIX}docs", patrol_record.read_patrols, "巡回の記録"),
    ],
)
def test_読み取れない記録は_コミットを添えて止まる(tmp_path: Path, ref: str, read: Callable[[Path], Any], said: str, message: str) -> None:
    git_sandbox.sh(tmp_path, "init", "-q", "--bare", "origin.git")
    git_sandbox.sh(tmp_path, "clone", "-q", "origin.git", "one")
    one = tmp_path / "one"
    sha = ref_notes.write_unless_moved(git.Git(one), "origin", ref, message, "")
    with pytest.raises(ref_notes.NoteError, match=f"^{said} {sha} を読み取れない: "):
        read(one)
