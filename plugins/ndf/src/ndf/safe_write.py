"""ファイルを、書き終えてから 1 回だけ名前を付けて公開する。

`ndf.core.places` を読めない hook のエントリポイントからも呼べるよう、標準ライブラリだけを読む。
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path


def publish_new(path: Path, data: bytes) -> bool:
    """`path` が無ければ、中身を書き終えた一時のファイルを `0600` でその名前へリンクして公開する（既にあれば上書きせず偽）。

    読み手が作りかけの空のファイルを見ないよう、名前は中身がそろってから付ける。"""
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        try:
            os.write(fd, data)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.link(tmp, path)
        return True
    except FileExistsError:  # noqa: NDF401 ファイル: 同時に作った別の処理が先に名前を付けた。呼び手はその中身を読む
        return False
    finally:
        tmp.unlink(missing_ok=True)
