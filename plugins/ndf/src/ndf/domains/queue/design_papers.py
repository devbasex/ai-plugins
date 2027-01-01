"""設計の承認の資料に載せるファイルを、人へ見せられる件数に収める（#8038）。

設計書は必ず残し、画面モックだけをまとめる。載せなかった数は承認の文に出すので、読む人は省いたことに気付ける。
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from pathlib import PurePosixPath
from typing import NamedTuple

from ndf.contracts import limits
from ndf.domains.ask import prepare

_TARGET = 1  # 対象（設計の PR）も、資料と同じ上限に数える
_LINK = 1  # 載せなかった画面モックを見る所への 1 件
_WIDTH_MARK = "--"  # 撮った画像の名前は `<画面>--<状態>--<幅の名前>.png`


class Papers(NamedTuple):
    """資料に載せるファイルと、載せなかった画面モックの数。"""

    shown: list[str]
    omitted: int


def fitted(files: Sequence[str], mocks: Collection[str], evidence: int) -> Papers:
    """設計書と画面モックの並び `files` のうち載せるもの（渡した順）。`mocks` は `files` の中の画面モック、`evidence` は質問の根拠の数（資料と同じ上限に数える）。
    上限を超えるなら画像を元の HTML に代表させ、なお超えれば画面モックを 1 つも載せない。"""
    room = int(limits.value(prepare.LIMIT, "count")) - evidence - _TARGET - (len(files) - len(mocks))
    if len(mocks) <= room:
        return Papers(list(files), 0)
    pages = {_stem(m) for m in mocks if _is_page(m)}
    chosen = {m for m in mocks if _is_page(m) or not _is_shot_of(m, pages)}
    kept = chosen if len(chosen) + _LINK <= room else set()
    return Papers([f for f in files if f not in mocks or f in kept], len(mocks) - len(kept))


def _is_page(mock: str) -> bool:
    return mock.lower().endswith(".html")


def _stem(path: str) -> str:
    """拡張子を除いたパス。"""
    return str(PurePosixPath(path).with_suffix(""))


def _is_shot_of(image: str, pages: Collection[str]) -> bool:
    """画像 `image` が、拡張子を除いたパス `pages` のどれかの HTML を撮ったものか。"""
    stem = _stem(image)
    return stem in pages or stem.rpartition(_WIDTH_MARK)[0] in pages
