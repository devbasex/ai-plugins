"""ディレクトリを作れたら持つ錠（claude 本体と同じ形）の待ち（#4330）。

`mkdir` が成り立つまで上限の時刻まで作り直す。待ちの間隔と上限、古い錠の扱いは呼び手が決める。
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Optional, Union

import tenacity


def wait(
    make: Callable[[], object],
    deadline: float,
    interval: float,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
    stale: Callable[[], bool] = lambda: False,
) -> bool:
    """`make`（錠のディレクトリを作る）が `FileExistsError` の間、`interval` 秒ごとに作り直す。作れたら真、時刻 `deadline`（`clock` の値）を
    過ぎたら偽。`stale` が真なら（古い錠を消した）待たずに作り直す。ほかの `OSError` はそのまま出す。
    """

    def take() -> Optional[bool]:
        try:
            make()
        except FileExistsError:
            return None if stale() else False
        return True

    return tenacity.Retrying(
        retry=tenacity.retry_if_result(lambda got: got is not True),
        stop=lambda state: state.outcome is not None and state.outcome.result() is False and clock() >= deadline,
        wait=lambda state: interval if state.outcome is not None and state.outcome.result() is False else 0,
        sleep=lambda seconds: sleep(seconds) if seconds else None,
        retry_error_callback=lambda state: False,
    )(take)


def drop_stale(lock: Union[str, Path], seconds: float, dir_fd: Optional[int] = None) -> bool:
    """更新の時刻が `seconds` 秒より古い錠を消したら真（消えていても真で取り直す）。"""
    try:
        if time.time() - os.stat(lock, dir_fd=dir_fd).st_mtime <= seconds:
            return False
        os.rmdir(lock, dir_fd=dir_fd)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 待つ間にオーナーが返した
        return True
    except OSError:  # noqa: NDF401 ファイル: 調べられない錠は持たれているとみなして待つ
        return False
    return True
