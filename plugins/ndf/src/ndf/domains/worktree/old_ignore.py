"""前のバージョンの NDF が `.ndf/.gitignore` に足して未コミットのまま残した行を、リポジトリの `info/exclude` へ移す（#7394）。

移すのは、メインディレクトリの `.ndf/.gitignore` が、HEAD の中身の末尾に NDF が足す行だけを加えたものであるときに限る。人が書いた変更や、
インデックスに載せた変更があれば触らない。
"""

from __future__ import annotations

from collections.abc import Collection
from pathlib import Path
from typing import Optional

from ndf.adapters.git import Git
from ndf.core import places

# リポジトリの根からの `.gitignore` のパス
IGNORE = f"{places.relpath('ndf-main')}/.gitignore"


def only_added(before: bytes, now: bytes, lines: Collection[str]) -> bool:
    """`now` が、`before` の末尾に `lines` の行だけを足した中身か。"""
    head = before + b"\n" if before and not before.endswith(b"\n") else before
    if not now.startswith(head) or not now.endswith(b"\n"):
        return False
    added = now[len(head) :].splitlines()
    return bool(added) and {line.decode("utf-8", "replace") for line in added} <= set(lines)


def take_back(main: Git) -> Optional[bytes]:
    """NDF が足した行だけの変更なら、無視を `info/exclude` へ移して HEAD の中身へ戻し、戻す前の中身を返す。違えば触らずに None。"""
    root = main.workdir()
    target: Path = root / IGNORE
    if target.is_symlink() or not target.is_file():
        return None
    committed, staged = main.blobs(f"HEAD:{IGNORE}", f":{IGNORE}")
    now, files = target.read_bytes(), places.local_files("ndf-main")
    if committed != staged or not only_added(committed or b"", now, files.values()):
        return None
    for row in files:
        places.prepare_file(row, root)  # 先に無視させる。行を外した後に、個人設定が未追跡のファイルとして出ない
    if committed is None:
        target.unlink()
    else:
        target.write_bytes(committed)
    return now
