"""ラウンドの差分の起点（`round_ranges`）と、相手役へ渡す差分のファイル（`round_diffs`）を決める（#3780・#3702・#4850 の決定 8）。

`drive.py` をファイルの上限（`rules.json` の `max_lines`）の内に収めるために分けた。`drive` を import しない。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.domains.crossreview import changes, reviewing, round_scope, scope_decide

# マージ先のマージと衝突して、帰属を判定できないファイルの注意（#4850 の決定 8）
UNKNOWN_FILES = "マージ先のマージが衝突した {n} 件のファイルは、塊の帰属を判定できない"


class Ranges(NamedTuple):
    """ラウンドの差分の起点。`prev` は起点の head（無ければ全差分）、`since` は実装の PR の起点（設計の PR は None）、`lines` は
    線引きの起点の head（線引きをしないラウンドは None）、`listed` はこのラウンドで読んだ差分の一覧。"""

    prev: Optional[str]
    since: Optional[round_scope.Since] = None
    lines: Optional[str] = None
    listed: Optional[changes.Listings] = None


def round_ranges(run: Any, basis: scope_decide.Basis, current: changes.Range) -> Ranges:
    """目的ごとの差分の起点。設計の PR は収束の使い回しと同じ条件、実装の PR は相手役・読んだ PR・比較先のブランチ・履歴だけで決める（#3780・#3702）。"""
    if run.cfg.every_section:
        return Ranges(round_scope.previous_head(run.g, run.data, basis, current.head))
    since = round_scope.read_since(run.g, run.data, basis, current)
    if since is not None and not since.comparable:
        run.warnings.append(round_scope.UNCOMPARABLE)
        return Ranges(None)
    listed: changes.Listings = {} if since is None else since.listed
    lines = _line_start(run, since, current, listed)
    return Ranges(None if since is None else since.previous.head, since, lines, listed)


def _line_start(run: Any, since: Optional[round_scope.Since], current: changes.Range, listed: changes.Listings) -> Optional[str]:
    """線引きの起点の head。前に全員が結果を返したラウンドが無いか、比較基点の変化で PR の変更にファイルが足されたか、足されたかを
    調べられなければ None（線引きをしない。全差分を読むラウンドでも起点があれば線引きする。#3780）。"""
    # 差分の起点と同じ head なら、祖先の確かめを繰り返さない
    origin = round_scope.line_origin(run.g, run.data, current.head, None if since is None else since.previous.head)
    if origin is None:
        return None
    if origin.base != current.base:
        # 差分の起点と同じラウンドなら、`read_since` が探した結果を使う
        same = since is not None and since.previous == origin
        added = since.added if same else changes.new_in_pr(run.g, origin, current, listed)
        if added is None or added:
            return None
    return origin.head


def round_diffs(
    run: Any, round_no: int, scope: scope_decide.Scope, ranges: Ranges, current: changes.Range
) -> tuple[Path, Path, changes.MergedDiff]:
    """相手役へ渡すラウンドの差分と、前の head からの差分のファイル（前の head が無ければ、後ろはラウンドの差分）、ラウンドの差分の
    帰属。どの差分もマージ先のマージで入った変更を差し引く（#4850 の決定 8）。"""
    since = ranges.since if scope.base is not None else None
    merged = reviewing.merged_diff(run, since.previous.head if since is not None else scope.base or current.base, current.head)
    if since is not None:
        merged = changes.with_new_in_pr(run.g, merged, current, since.added, since.listed)
    if merged.unknown:
        run.warnings.append(f"round {round_no}: " + UNKNOWN_FILES.format(n=len(merged.unknown)))
    diff = reviewing.write_since_diff(run, round_no, merged)
    if ranges.prev is None or scope.base is not None:
        return diff, diff, merged
    # 全差分を渡すラウンドでも、前の head からの差分はここで 1 回だけ作り、相手役の全員に渡す（相手役ごとに作らせない。#4285）
    return diff, reviewing.write_diff(run, round_no, "-since.diff", ranges.prev, current.head), merged
