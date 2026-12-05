"""ランチャーとプラグインのランチャーの食い違いの確かめ（#5214 の決定 3）。

ランチャー（`cli/src/ndf_cli/__init__.py`）は入れた先へ写しが残るので、プラグインの更新で中身が変わると古いまま動く。
ランチャーが起動のたびに渡す `NDF_LAUNCHER_DIGEST`（自分のファイルの SHA-256）を、プラグインの同じファイルの SHA-256 と比べる。
`ndf self` のサブコマンドは、ここへ同じ Issue の後のタスクで足す。
"""

from __future__ import annotations

import hashlib
from pathlib import Path

LAUNCHER_REL = Path("cli/src/ndf_cli/__init__.py")


def launcher_hint(root: Path, digest: str | None, name: str, version: str) -> str | None:
    """`digest`（`_run` が環境から外した `NDF_LAUNCHER_DIGEST` の値。無ければ None）がプラグインのランチャーと違えば入れ直しの 1 行。

    `name`・`version` は、起動のときに読んだプラグインの定義の値（`PluginIdentity`）を受け取り、読み直さない。
    """
    if digest is None:
        return None
    launcher = root / LAUNCHER_REL
    try:
        if hashlib.sha256(launcher.read_bytes()).hexdigest() == digest:
            return None
    except OSError:  # noqa: NDF401 ファイル: 読めないプラグインのランチャーとは比べられないので、入れ直しの案内を出さない
        return None
    return f"{name}: 入れたランチャーがプラグイン {version} のランチャーと違う。{name} self install で入れ直す"
