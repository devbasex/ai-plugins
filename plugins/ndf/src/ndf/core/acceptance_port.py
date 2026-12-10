"""チケットの本文を、手元の確認の記録と合わせて読む口と、その途中で上書きした編集の報告（#5418）。

読み方の実装は `loop/acceptance.ticket_bodies` が持つ。リリースの対応の記録を作る処理（`release/acceptance_ensure.py`）も同じ読み方が必要だが、
`release` は `loop` より先に組む部品で `loop` を読めないので、全層より上のエントリポイント（`ndf/__main__.py`）が `set_reader` で差し込む。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

from ndf.core import issue_body, tracker

# メインディレクトリと番号 → 番号ごとの本文（Redmine に無いチケットは None）
Reader = Callable[[Path, Sequence[int]], Mapping[int, Optional[str]]]

_held: dict[str, Reader] = {}
# このプロセスが上書きした編集と、上書きしたかを確かめられない書き込み。`with_overwrites` が結果へ移して空にする
_overwrites: list[tuple[int, Optional[tuple[tracker.Overwrite, ...]]]] = []


def set_reader(reader: Reader) -> None:
    """本文の読み方の実装を差し込む。"""
    _held["reader"] = reader


def bodies_with_pending(main: Path, issues: Sequence[int]) -> Mapping[int, Optional[str]]:
    """差し込まれた読み方で本文を読む。差し込まれていなければ、手元の記録の欠けた本文を返さずに `ConfigError` で止まる。"""
    if "reader" not in _held:
        raise tracker.ConfigError("チケットの本文を手元の確認の記録と合わせて読む処理が差し込まれていない（`ndf` のコマンドから実行する）")
    return _held["reader"](main, issues)


def note_overwrites(issue: int, overwritten: Optional[tuple[tracker.Overwrite, ...]]) -> None:
    """手元の記録を本文へ書く間に上書きした編集を、コマンドの結果に載せるために覚える。"""
    if overwritten != ():
        _overwrites.append((issue, overwritten))


def with_overwrites(out: dict[str, Any]) -> dict[str, Any]:
    """覚えた上書きを、コマンドの結果 `out`（停止の結果を含む）の `outputs` と `warnings` に足す。

    本文を読むだけのコマンドや途中で止まったコマンドでも伝わるよう、結果を出す 1 か所でこれを通す。"""
    found = list(_overwrites)
    _overwrites.clear()
    return issue_body.add_overwrites(out, found)
