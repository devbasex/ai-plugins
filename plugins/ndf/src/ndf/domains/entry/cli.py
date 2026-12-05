"""ランチャーとプラグインのランチャーの食い違いの確かめ（#5214 の決定 3）。

ランチャー（`cli/src/ndf_cli/` のパッケージ）は入れた先へ写しが残るので、プラグインの更新で中身が変わると古いまま動く。
ランチャーが起動のたびに渡す `NDF_LAUNCHER_DIGEST`（自分のパッケージの `.py` のファイルすべてのダイジェスト）を、
プラグインの同じパッケージのダイジェストと比べる。計算はランチャーの `digest.py` の 1 か所にあり、本体はそれをパスで読んで使う。
`ndf self` のサブコマンドは、ここへ同じ Issue の後のタスクで足す。
"""

from __future__ import annotations

import functools
import importlib.util
import sys
from collections.abc import Callable
from pathlib import Path

LAUNCHER_REL = Path("cli/src/ndf_cli")
# この本体と同じプラグインのランチャーの、ダイジェストの計算（標準ライブラリだけを読むモジュール）
DIGEST_MODULE = Path(__file__).resolve().parents[4] / LAUNCHER_REL / "digest.py"


@functools.cache
def _package_digest() -> Callable[[Path], str]:
    spec = importlib.util.spec_from_file_location("ndf_launcher_digest", DIGEST_MODULE)
    module = importlib.util.module_from_spec(spec)
    # 入れたプラグインのランチャーのディレクトリへ `__pycache__` を書かない（ダイジェストを計算する側が中身を変えない）
    keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = keep
    return module.package_digest


def launcher_hint(root: Path, digest: str | None, name: str, version: str) -> str | None:
    """`digest`（`_run` が環境から外した `NDF_LAUNCHER_DIGEST` の値。無ければ None）がプラグインのランチャーと違えば入れ直しの 1 行。

    `name`・`version` は、起動のときに読んだプラグインの定義の値（`PluginIdentity`）を受け取り、読み直さない。
    """
    if digest is None:
        return None
    try:
        if _package_digest()(root / LAUNCHER_REL) == digest:
            return None
    except OSError:  # noqa: NDF401 ファイル: 読めないプラグインのランチャーとは比べられないので、入れ直しの案内を出さない
        return None
    return f"{name}: 入れたランチャーがプラグイン {version} のランチャーと違う。{name} self install で入れ直す"
