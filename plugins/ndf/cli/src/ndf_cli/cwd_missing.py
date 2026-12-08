"""消えた作業ディレクトリの表示と案内の文（#5331 の決定 5・6）。標準ライブラリだけを読み、ほかのモジュールを import しない。

ランチャー（`launch.main`）と、プラグインの `bin/start.py`（`bin/ndf` が依存を用意する前に呼ぶ `emit_cwd_missing`）の両方がここを読む。
`start.py` はパッケージを import せずにこのファイルを直に読むので、相対 import を足さない。
"""

from __future__ import annotations

from collections.abc import Mapping

UNKNOWN = "（不明）"


def label(environ: Mapping[str, str]) -> str:
    """消えた作業ディレクトリの表示。`PWD` が絶対パスならその値、無いか相対なら「（不明）」。"""
    pwd = environ.get("PWD", "")
    return pwd if pwd.startswith("/") else UNKNOWN


def message(environ: Mapping[str, str]) -> str:
    """作業ディレクトリが読めないときの案内の文。"""
    return f"作業ディレクトリ {label(environ)} が無い。在るディレクトリへ移ってから実行し直す"
