"""重なってもマージで解くファイルの一覧（#5298）: gitignore の書式の行から作る値。DB も設定ファイルも読まない。

規則の関数は計画の記録から畳み込んだ値だけを読む。`progress` の下で `pathspec` を読むのはこのモジュールだけにし、
一覧を作るのは `build_merge_files` だけにする（行の検証もここで済ませ、当たるかの判定の時点で例外を出さない）。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Optional

import pathspec


@dataclass(frozen=True)
class MergeFiles:
    """一覧。`lines` は設定に書かれた順の行、`spec` は一覧の本体（一覧が空なら None）、`negated` は `!` で始まる行があるか。

    値の比べ方は `lines` だけで決める（`spec` は `lines` から作るので、同じ行の一覧は等しい）。
    """

    lines: tuple[str, ...] = ()
    spec: Optional[pathspec.GitIgnoreSpec] = field(default=None, compare=False)
    negated: bool = False

    def matches(self, path: str) -> bool:
        """パスが一覧に当たるか。一覧が空なら偽。"""
        return self.spec is not None and self.spec.match_file(path)


def build_merge_files(lines: Sequence[str]) -> MergeFiles:
    """gitignore の書式の行から一覧を作る。作れない行があれば `ValueError`（`pathspec` の `GitIgnorePatternError`）。

    正規表現にできない行（文字範囲の始点と終点が逆の `[z-a]` など）で `pathspec` が出す `re.error` も `ValueError` にそろえる
    （元の例外は `__cause__`。文には行の原文を載せない）。
    """
    got = tuple(lines)
    if not got:
        return MergeFiles()
    try:
        spec = pathspec.GitIgnoreSpec.from_lines(got)
    except re.error as exc:
        raise ValueError(type(exc).__name__) from exc
    return MergeFiles(got, spec, any(line.startswith("!") for line in got))
