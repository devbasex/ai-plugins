"""ランチャーの中身のダイジェスト（`NDF_LAUNCHER_DIGEST`）の計算（#5214 の決定 3）。

ランチャーは自分のパッケージに、本体の `launcher_hint` はプラグインの `cli/src/ndf_cli/` に、この同じ関数を使う。
本体はこのファイルをパスで読み込むので、標準ライブラリだけを読み、パッケージの兄弟のモジュールを import しない。
"""

from __future__ import annotations

import hashlib
from pathlib import Path


def package_digest(package: Path) -> str:
    """パッケージの `.py` のファイルすべてを、パッケージの中の相対パスの順に「相対パス・NUL・中身」で SHA-256 へ通した値（16 進）。

    パッケージのディレクトリが無ければ `FileNotFoundError`（空のパッケージの値と区別する）。
    """
    if not package.is_dir():
        raise FileNotFoundError(package)
    files = sorted((path.relative_to(package).as_posix(), path) for path in package.rglob("*.py"))
    hashed = hashlib.sha256()
    for name, path in files:
        hashed.update(name.encode("utf-8"))
        hashed.update(b"\0")
        hashed.update(path.read_bytes())
    return hashed.hexdigest()
