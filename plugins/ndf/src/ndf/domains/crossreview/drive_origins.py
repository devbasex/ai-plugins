"""新しい指摘の出所をラウンドの記録と指摘の行に書く（#4850 の決定 10）。`drive` から、指摘をジャーナルへ入れた後に呼ぶ。

指摘の場所の行を最後に変えたコミットを `git blame` で引き、起点より後の、cross-review が作ったコミット（ラウンドの記録の `fixes`）
なら `fix`、起点より後のほかのコミットなら `change`、起点以前のコミットなら `earlier`、行を読めなければ `unknown` にする。

`drive.py` をファイルの上限（`rules.json` の `max_lines`）の内に収めるために分けた。`drive` を import しない。
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any, Optional

from ndf.domains.crossreview import changes, leftover_decide, reviewing, store
from ndf.domains.crossreview import finish_decide as fin


def _place(row: Mapping[str, Any]) -> tuple[Optional[str], Optional[int]]:
    """指摘の行の場所。PR の差分に載らないという記録（`OFF_DIFF`）があっても、指した行の出所は読める。"""
    return leftover_decide.location({k: v for k, v in row.items() if k != leftover_decide.OFF_DIFF})


def _kind(blamed: Mapping[str, Mapping[int, Optional[str]]], path: Optional[str], line: Optional[int], fixes: Collection[str]) -> str:
    """指摘の場所 `path`・`line` の出所。`blamed` はファイルごとの、行を最後に変えたコミット。"""
    if path is None or line is None or line not in blamed[path]:
        return fin.ORIGIN_UNKNOWN
    commit = blamed[path][line]
    if commit is None:
        return fin.ORIGIN_EARLIER
    return fin.ORIGIN_FIX if commit in fixes else fin.ORIGIN_CHANGE


def _mark_and_count(run: Any, prep: reviewing.Prepared, fresh: Collection[str]) -> dict[str, int]:
    """新しい指摘 `fresh` の出所を指摘の行に書き、出所ごとの数を返す。`git blame` はファイルごとに 1 回だけ起動する。"""
    rounds = store.list_of(run.data, store.ROUNDS)
    # 差分の起点は、相手役が読めずに止まったラウンドを飛ばすので、1 つ前のラウンドに限らず全部の記録の修正を照らす
    # （起点以前の修正は `blame_lines` が None にするので、`fix` に数えない）
    fixes = frozenset(c for r in rounds for c in store.list_of(r, fin.FIXES))
    places = {fid: _place(run.journal.rows[fid]) for fid in fresh}
    wanted: dict[str, list[int]] = {}
    for path, line in places.values():
        if path is not None and line is not None:
            wanted.setdefault(path, []).append(line)
    blamed = {path: changes.blame_lines(run.g, str(prep.scope.base), prep.head, path, lines) for path, lines in wanted.items()}
    origins = {fid: _kind(blamed, path, line, fixes) for fid, (path, line) in places.items()}
    run.journal.mark_origins(origins)
    return {kind: sum(found == kind for found in origins.values()) for kind in fin.ORIGIN_KINDS}


def record_origins(run: Any, record: dict[str, Any], prep: reviewing.Prepared) -> None:
    """前の head からの差分を読んだラウンドなら、新しく出たか戻った指摘の出所の数を `record["origins"]` に書く。全差分を読んだ
    ラウンドは、指摘が前の修正の後に生まれたかを分けないので書かない。"""
    if prep.scope.base is not None:
        record[fin.ORIGINS] = _mark_and_count(run, prep, run.journal.arrived)
