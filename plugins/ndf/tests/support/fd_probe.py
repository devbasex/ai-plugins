"""呼び出しが開いた記述子を閉じ忘れていないかを、procfs（`/proc/self/fd`）に頼らずに確かめる。

`os.open` を包んで返した記述子を記録し、呼び出しの後に `os.fstat` で開いたまま残っているものを返す。macOS でも動く。
"""

from __future__ import annotations

import os
from typing import Any, Callable

import pytest


def left_open(monkeypatch: pytest.MonkeyPatch, call: Callable[[], Any]) -> list[int]:
    """`call` の中で `os.open` が開いた記述子のうち、`call` を終えた後も開いている番号。"""
    opened: list[int] = []
    real_open = os.open

    def tracked(*args: Any, **kwargs: Any) -> int:
        fd = real_open(*args, **kwargs)
        opened.append(fd)
        return fd

    with monkeypatch.context() as patch:
        patch.setattr(os, "open", tracked)
        call()
    still: list[int] = []
    for fd in opened:
        try:
            os.fstat(fd)
        except OSError:
            continue
        still.append(fd)
    return still
