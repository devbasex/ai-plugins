"""進捗のテストが共有する偽物の進捗記録と、隣のテストモジュールの読み込み。

`test_late_answer.py` と `test_reopen_operations.py` が同じものを別々に持っていたので 1 つにした。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

from ndf.adapters.github import GitHubError


def load_sibling(test_file: str, name: str) -> ModuleType:
    """`test_file` と同じディレクトリにある `name.py` を読み込んで返す。"""
    spec = importlib.util.spec_from_file_location(name, Path(test_file).with_name(f"{name}.py"))
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Records:
    """Issue の本文に書く進捗記録の偽物。`broken` を立てると読み出しが GitHub の失敗になる。"""

    def __init__(self) -> None:
        self.bodies: dict[int, str] = {}
        self.broken = False

    def read(self, number: int) -> str:
        if self.broken:
            raise GitHubError("書けない", 502)
        return self.bodies.get(number, "本文\n")

    def write(self, number: int, body: str) -> None:
        self.bodies[number] = body
