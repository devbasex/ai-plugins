"""作業場所の中のパスとファイルの読み出し（#5300。人に聞く一覧・移行・片付けが共有する、ほかの記録の部品に依存しない部品）。

確かめた中身のときだけ置き換える操作は、移行の記録に退避の対応を書くので `issues_replace` に置く。"""

from __future__ import annotations

import errno
import os


NOT_EMPTY = (errno.ENOTEMPTY, errno.EEXIST)  # `rmdir` が空でないディレクトリに返す errno（OS で違う）


def remove_empty_dir(dir_fd: int, name: str, keep: tuple[int, ...] = ()) -> bool:
    """開いたディレクトリ `dir_fd` の直下の `name` を `rmdir` で消し、消したら真。

    空でなければ（`NOT_EMPTY`）か、呼び出し側が許す errno（`keep`。無い `ENOENT`・ディレクトリでない `ENOTDIR` など）なら
    残して偽。ほかの失敗は `OSError` のまま上げる。`rmdir` は空のディレクトリしか消さず、リンクもたどらない。"""
    try:
        os.rmdir(name, dir_fd=dir_fd)
    except OSError as exc:
        if exc.errno not in NOT_EMPTY + keep:
            raise
        return False
    return True
