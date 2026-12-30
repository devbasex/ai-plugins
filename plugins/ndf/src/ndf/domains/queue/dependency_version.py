"""依存のバージョンの文字列を読み、新しさを比べる（#7716）。"""

from __future__ import annotations

import re
from typing import NamedTuple, Optional

from packaging.version import InvalidVersion, Version

# 数字とピリオドだけのバージョン。前に付く字（`v`・`pkg/v`）は分け、後ろに字の付くバージョン（プレリリースなど）は読まない
_PLAIN = re.compile(r"^(?P<prefix>.*?)(?P<numbers>\d+(?:\.\d+)*)$")


class Numbered(NamedTuple):
    """数字だけのバージョン。`prefix` は前に付く字。"""

    prefix: str
    numbers: tuple[int, ...]

    @property
    def family(self) -> str:
        """同じもののバージョンを並べるための、前に付く字（末尾の `v` は、付けたり付けなかったりするので除く）。"""
        return self.prefix.removesuffix("v")


def read_numbered(text: str) -> Optional[Numbered]:
    """タグかバージョンを、数字だけのバージョンとして読む。読めなければ None。"""
    found = _PLAIN.match(text.strip())
    return Numbered(found["prefix"], tuple(int(part) for part in found["numbers"].split("."))) if found else None


def to_ordered(text: str) -> Optional[Version]:
    """パッケージのバージョン。比べられない形なら None。"""
    try:
        return Version(text)
    except InvalidVersion:  # noqa: NDF401 利用者の入力: 比べられない形のバージョンは、呼ぶ側が比べずに扱う
        return None
