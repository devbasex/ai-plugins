"""ランチャーとプラグインのランチャーの食い違いの確かめ（#5214 の決定 3）。

ランチャー（`cli/src/ndf_cli/__init__.py`）は入れた先へ写しが残るので、プラグインの更新で中身が変わると古いまま動く。
ランチャーが起動のたびに渡す `NDF_LAUNCHER_DIGEST`（自分のファイルの SHA-256）を、プラグインの同じファイルの SHA-256 と比べる。
`ndf self` のサブコマンドは、ここへ同じ Issue の後のタスクで足す。
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from ndf import identity

LAUNCHER_REL = Path("cli/src/ndf_cli/__init__.py")


def launcher_hint(root: Path, digest: str | None) -> str | None:
    """`digest`（`_run` が環境から外した `NDF_LAUNCHER_DIGEST` の値。無ければ None）がプラグインのランチャーと違えば入れ直しの 1 行。"""
    if digest is None:
        return None
    launcher = root / LAUNCHER_REL
    if not launcher.is_file() or hashlib.sha256(launcher.read_bytes()).hexdigest() == digest:
        return None
    name = identity.name_of(root)
    return f"{name}: 入れたランチャーがプラグイン {identity.version_of(root)} のランチャーと違う。{name} self install で入れ直す"
