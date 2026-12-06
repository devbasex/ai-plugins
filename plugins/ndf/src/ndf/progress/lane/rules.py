"""計画の決まり（#3097）: レーンをまたぐ制約（I13・I18・I19・I21・I12a）と、次に始める行・レーンの状態の判定。

どれも計画のステートマシンとレーンのステートマシンの畳み込み（`ndf.progress.lane.types`）を受ける純粋な関数で、DB を読まない。
"""

from __future__ import annotations

import collections
import dataclasses
import fnmatch
import graphlib
import itertools
from collections.abc import Callable, Collection, Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf.contracts import limits
from ndf.core.plan import queue_decide
from ndf.progress import definition, model, stages
from ndf.progress.store import TOUCHES
from ndf.progress.lane.types import (
    CANCELLED,
    COMPLETED,
    DONE_STATES,
    FAILURES,
    PENDING,
    RUNNING,
    TOUCHES_OVERLAP,
    WAITING_AFTER,
    Lanes,
    LaneRow,
    LaneSpec,
    PlanView,
    row_mode,
)

# 設計の結果を機械で読む工程（この工程を持つモードの行だけが、設計の値を待つ）
DESIGN_STAGE = stages.REVIEW_STAGE_ID


def _rows_of(lanes: Lanes, name: str) -> list[LaneRow]:
    """レーンの行（計画に無いレーンなら空）。"""
    return list(lanes[name]) if name in lanes else []


def _next_of(edges: Mapping[tuple[str, str], set[tuple[str, str]]], node: tuple[str, str]) -> set[tuple[str, str]]:
    return edges[node] if node in edges else set()


def _target(ref: str) -> tuple[str, Optional[str]]:
    lane, _, row = ref.partition("/")
    return lane, (row if row else None)  # noqa: NDF501 ファイル: 計画の参照に行の名前が無ければレーン全体を指す


def _rows_matching(rows: list[LaneRow], row: Optional[str]) -> list[LaneRow]:
    """`after` の参照が指す行。行の名前（`row`）が無ければレーンの全行。"""
    return [r for r in rows if row is None or r.key == row]


def after_met(ref: str, lanes: Lanes) -> bool:
    """`after` の 1 つが満たされたか。行なら完了か中止、レーンなら全行が完了か中止。"""
    lane, row = _target(ref)
    rows = _rows_matching(_rows_of(lanes, lane), row)
    return bool(rows) and all(r.state in DONE_STATES for r in rows)


def _after_errors(view: PlanView, lanes: Lanes) -> list[str]:
    errs = []
    for spec in view.lanes.values():
        for lane, row in map(_target, spec.after):
            if lane not in view.lanes or lane == spec.name:
                errs.append(f"レーン {spec.name} の after の先 {lane} が計画に無い")
            elif row is not None and row not in {r.key for r in _rows_of(lanes, lane)}:
                errs.append(f"レーン {spec.name} の after の先 {lane}/{row} がレーンの順番表に無い")
    graph = {s.name: {_target(a)[0] for a in s.after} for s in view.lanes.values()}
    try:
        graphlib.TopologicalSorter(graph).prepare()
    except graphlib.CycleError as exc:
        errs.append(f"after が輪になる（I21）: {' → '.join(exc.args[1])}")
    return errs


def _live_lanes(view: PlanView, lanes: Lanes) -> list[str]:
    """終わっていないレーン（未着手か実行中の行を持つ）。終わったレーンは重なりに数えない（#3021）。"""
    return [name for name in view.lanes if any(r.live for r in _rows_of(lanes, name))]


def _same_repo(view: PlanView, a: str, b: str) -> bool:
    """2 つのレーンが同じリポジトリで動くか（`repo` を定義しないレーンは計画のリポジトリ。規則は `PlanView.lane_repo`）。"""
    return view.lane_repo(a) == view.lane_repo(b)


def _issue_errors(view: PlanView, lanes: Lanes, live: list[str]) -> list[str]:
    errs = []
    for a, b in itertools.combinations(live, 2):
        if not _same_repo(view, a, b):
            continue
        hit = set().union(*(r.issues() for r in lanes[a] if r.live)) & set().union(*(r.issues() for r in lanes[b] if r.live))
        if hit:
            errs.append(f"レーン {a} と {b} の間で課題が重なる（I19）: {', '.join(f'#{n}' for n in sorted(hit))}")
    return errs


_GLOB_CHARS = "*?["


def _literal_prefix(pattern: str) -> Optional[str]:
    """glob の最初の特殊文字より前の部分。glob でなければ None。"""
    cut = [pattern.index(c) for c in _GLOB_CHARS if c in pattern]
    return pattern[: min(cut)] if cut else None


def touch_hit(x: str, y: str) -> bool:
    """触る場所の 2 つが重なるか。接頭辞か glob が当たれば重なる。

    両方が glob なら、一致するパスの共通部分を正確には求めず、特殊文字より前の部分が一方の接頭辞であれば
    重なるとみなす（安全側。`src/*/foo.py` と `src/bar/*.py` は `src/bar/foo.py` を共に含む）。
    """
    px, py = x.rstrip("/"), y.rstrip("/")
    if px == py or px.startswith(py + "/") or py.startswith(px + "/"):
        return True
    lx, ly = _literal_prefix(px), _literal_prefix(py)
    if lx is not None and ly is not None:
        return lx.startswith(ly) or ly.startswith(lx)
    return fnmatch.fnmatch(px, py) or fnmatch.fnmatch(py, px)


def _after_sources(ref: str, lanes: Lanes, ended: bool) -> list[tuple[str, str]]:
    """`after` の 1 つが指す起点の行。行の指定ならその行、レーンならその末尾の行。レーンに行が無ければ空。

    `ended` が真なら、起点のうち終わった（完了か中止の）行だけを採る。設計中でない（実装を始めた・終わった）行の前に
    あるのは、その時点で終わっていた起点の行だけだからである（決定 14）。
    """
    lane, row = _target(ref)
    return [(lane, key) for key in _after_source_keys(_rows_of(lanes, lane), row, ended)]


def _after_source_keys(rows: list[LaneRow], row: Optional[str], ended: bool) -> list[str]:
    """`after` の起点のレーンの行 `rows` から、起点の行の名前を絞り込む（規則は `_after_sources`）。

    行の指定（`row`）で終わっていない行も採るときは、順番表に無い名前でもそのまま返す（無い名前は `_after_errors` が知らせる）。
    """
    if ended:
        return [r.key for r in _rows_matching(rows, row) if r.state in DONE_STATES]
    if row is not None:
        return [row]
    return [rows[-1].key] if rows else []


def _order_graph(view: PlanView, lanes: Lanes) -> dict[tuple[str, str], set[tuple[str, str]]]:
    """行の前後の鎖（レーンの中の並びと after）。辺は前の行 → 後の行。

    `after` の辺は行ごとに引く。起点の末尾から引くのは、`after` を待ってから進む行だけである。スプリントの行では設計中の行
    （未着手か、`gated` を持ちまだ実装を始めていない行。実装は `after` を満たすまで始まらない）、開発ループの行では未着手の行
    （行は `after` を満たすまで始まらない）。ほかの行（実装を始めた・終わった・`gated` を持たない更新の前の実行中の行）へは、
    起点の終わった行からだけ引く（決定 14・I5）。
    """
    edges: dict[tuple[str, str], set[tuple[str, str]]] = {}
    for name, rows in lanes.items():
        nodes = [(name, r.key) for r in rows]
        for a, b in itertools.pairwise(nodes):
            edges.setdefault(a, set()).add(b)
        spec = view.lanes.get(name)
        if not nodes or spec is None:
            continue
        for r in rows:
            fresh = r.state == PENDING if r.input.get("kind") == "loop" else r.design_phase
            for ref in spec.after:
                _link(edges, _after_sources(ref, lanes, ended=not fresh), (name, r.key))
    return edges


def _link(edges: dict[tuple[str, str], set[tuple[str, str]]], sources: list[tuple[str, str]], to: tuple[str, str]) -> None:
    """起点の行のそれぞれから行 `to` へ辺を引く。"""
    for src in sources:
        edges.setdefault(src, set()).add(to)


def _reach(edges: Mapping[tuple[str, str], set[tuple[str, str]]], start: tuple[str, str]) -> set[tuple[str, str]]:
    seen, todo = set(), [start]
    while todo:
        for nxt in _next_of(edges, todo.pop()) - seen:
            seen.add(nxt)
            todo.append(nxt)
    return seen


# 触る場所の重なりの知らせ（`TOUCHES_OVERLAP`。開くのは `touches_decide`）の、既定の順序の結果の語（#4304 の決定 10）
ORDERED, BASE_SYNC, CYCLE = "ordered", "base_sync", "cycle"


def _in_implementation(lanes: Lanes, name: str, row: str) -> bool:
    return any(r.key == row and r.implementing for r in _rows_of(lanes, name))


def _makes_cycle(view: PlanView, lanes: Lanes, later: str, first: tuple[str, str]) -> bool:
    """レーン `later` の `after` に行 `first` を足すと、行の順序のグラフ（`_order_graph`）が輪になるか。"""
    spec = view.lanes[later]
    added = dataclasses.replace(view, lanes={**view.lanes, later: dataclasses.replace(spec, after=(*spec.after, "/".join(first)))})
    return first in _reach(_order_graph(added, lanes), first)


def default_order(view: PlanView, lanes: Lanes, notice: Mapping[str, Any]) -> tuple[str, Optional[str], Optional[str]]:
    """重なりの知らせの中身から（結果の語, 後にするレーン, 足す `after`）を返す（#4304 の決定 10）。

    読むのは `lanes`（重なった 2 つのレーン）・`rows`（それぞれの行）・`design_files`（設計で確定した値どうしの重なり）・
    `reorderable`（`after` が効くレーン）だけである。`design_files` が空（変えたファイルだけの重なり。#4295 の受け入れ条件 5）か、
    どちらかの行が比較から外した作業（`view.released`。#4304 の I6）なら、`after` を足さず `base_sync` にする。
    片方だけが実装のフェーズに入っていれば入っていない側を、そうでなければレーンの名前の辞書順で後の側を後にする。
    後にする側が `reorderable` に無ければ先と後を入れ替える。足せなければ `base_sync`、足すと輪になれば `cycle`。
    """
    reorderable = set(notice["reorderable"]) if "reorderable" in notice else set()
    pair = sorted(zip(notice["lanes"], notice["rows"]))
    if not notice.get("design_files") or view.released.intersection(pair):
        return BASE_SYNC, None, None
    if not reorderable or len(pair) != 2:
        return BASE_SYNC, None, None
    first, later = pair
    if _in_implementation(lanes, *later) and not _in_implementation(lanes, *first):
        first, later = later, first
    for head, tail in ((first, later), (later, first)):
        if tail[0] not in reorderable:
            continue
        if _makes_cycle(view, lanes, tail[0], head):
            return CYCLE, None, None
        return ORDERED, tail[0], "/".join(head)
    return BASE_SYNC, None, None


def _concurrent(edges: Mapping[tuple[str, str], set[tuple[str, str]]], x: tuple[str, str], y: tuple[str, str]) -> bool:
    """2 つの行の間に前後の鎖が無いか（同時に動き得るか）。"""
    return y not in _reach(edges, x) and x not in _reach(edges, y)


def _concurrent_pairs(
    edges: Mapping[tuple[str, str], set[tuple[str, str]]], a: str, xs: list[LaneRow], b: str, ys: list[LaneRow]
) -> list[str]:
    """レーン a の行 xs と、レーン b の行 ys のうち、同時に動き得る組。"""
    return [f"{a}/{x.key}・{b}/{y.key}" for x, y in itertools.product(xs, ys) if _concurrent(edges, (a, x.key), (b, y.key))]


class Touch(NamedTuple):
    """触る場所の値 1 つ。`literal` が真なら Git のファイルパスそのもの（設計の記録と変えたファイル）で、
    glob と接頭辞として解釈しない。偽はレーンの触る場所の設定の値（パターン）である。"""

    value: str
    literal: bool


def covers(decl: str, path: str) -> bool:
    """パターン `decl` が、リテラルのパス `path` を含むか。`decl` だけを接頭辞か glob として解釈する。"""
    pattern, plain = decl.rstrip("/"), path.rstrip("/")
    if plain == pattern or plain.startswith(pattern + "/") or (path.endswith("/") and pattern.startswith(plain + "/")):
        return True
    return _literal_prefix(pattern) is not None and fnmatch.fnmatchcase(plain, pattern)


def touches_meet(a: Touch, b: Touch) -> bool:
    """2 つの触る場所の値が重なるか。比べ方はパターンかリテラルかで分ける（#4295）。"""
    if not a.literal and not b.literal:
        return touch_hit(a.value, b.value)
    if a.literal and b.literal:
        x, y = queue_decide._norm(a.value), queue_decide._norm(b.value)
        return x == y or (x.endswith("/") and y.startswith(x)) or (y.endswith("/") and x.startswith(y))
    pattern, literal = (a, b) if b.literal else (b, a)
    return covers(pattern.value, queue_decide._norm(literal.value))


def _touch_hits(xs: Sequence[Touch], ys: Sequence[Touch]) -> list[str]:
    """2 つの触る場所の並びの重なる組。"""
    return sorted({f"{x.value}・{y.value}" for x, y in itertools.product(xs, ys) if touches_meet(x, y)})


def row_touches(spec: LaneSpec, row: LaneRow) -> tuple[str, ...]:
    """行の触る場所の設定。作業から作った行は作業の触る場所、それ以外の行はレーンの `touches`（#4550）。"""
    return row.touches if row.work is not None and row.touches is not None else spec.touches


def _recorded(view: PlanView, lane: str, row: LaneRow) -> Optional[tuple[str, ...]]:
    """行の触る場所に使う設計の記録の一覧。無い・読めなかった記録か、記録の後に設定が直されたなら None。

    記録の後にレーンの触る場所の設定を変えた（`ndf lanes set --touches`）終わっていない行は、設定が勝つ。作業から作った行は
    レーンの設定を使わないので対象にしない。
    """
    key = (lane, row.key)
    got = view.touches[key] if key in view.touches else None
    if got is None or got.design is None:
        return None
    if row.live and row.work is None:
        if any(c.lane == lane and c.row is None and c.files is not None and c.seq > got.design_seq for c in view.scope_log):
            return None
    return got.design


def row_scope(view: PlanView, lane: str, row: LaneRow) -> tuple[Touch, ...]:
    """行の触る場所（#4295 の I1）。設計の記録があれば記録、無ければ設定。"""
    found = _recorded(view, lane, row)
    if found is not None:
        return tuple(Touch(v, True) for v in found)
    return tuple(Touch(v, False) for v in row_touches(view.lanes[lane], row))


def _uses_design_touches(view: PlanView, lane: str, row: LaneRow) -> bool:
    """設計の値を使う行か。`touches_from_design` のレーンの、設計の結果を持つモードの実装前のスプリントの行。"""
    return (
        view.lanes[lane].touches_from_design
        and row.input.get("kind") == "sprint"
        and row_mode(row) in view.design_modes
        and row.design_phase
    )


def touches_unsettled(view: PlanView, lane: str, row: LaneRow) -> bool:
    """設計の値を待つ行か。`touches_from_design` のレーンの、設計の結果を持つモードの実装前のスプリントの行で、設計の記録がまだ無い。"""
    key = (lane, row.key)
    return _uses_design_touches(view, lane, row) and (key not in view.touches or view.touches[key].design_seq == 0)


_Origin = tuple[tuple[Touch, ...], list[LaneRow]]


def _origins(view: PlanView, name: str, rows: list[LaneRow]) -> dict[tuple[str, ...], _Origin]:
    """レーンの終わっていない行を、触る場所の出どころのキーでまとめる（キー → 触る場所と行の並び）。

    設計の記録を使う行のキーは（レーン, `@row`, 行のキー）、作業から作った行は（レーン, 作業の名前）、それ以外の行はレーンの
    `touches` を共有するので（レーン,）。設計の値を待つ行は比べないので入れない（#4295）。
    触る場所を外した行（`view.released`。PR をマージした作業。#4304 の I6）も比較に入れない。
    """
    found: dict[tuple[str, ...], _Origin] = {}
    for row in rows:
        if not row.live or (name, row.key) in view.released or touches_unsettled(view, name, row):
            continue
        if _recorded(view, name, row) is not None:
            key: tuple[str, ...] = (name, "@row", row.key)
        else:
            key = (name, row.work) if row.work is not None else (name,)
        found.setdefault(key, (row_scope(view, name, row), []))[1].append(row)
    return found


@dataclasses.dataclass
class _TouchIndex:
    """I13 の検査で引く索引（`_touch_index`）。

    `keys` は触る場所の並び（番号 → 並び。リポジトリをまたいで共有し、同じ並びの組の比較を 1 回にする）。
    `groups` はレーン → （並びの番号, 出どころの行の並び）の並び。
    `holders` は並びの番号 → リポジトリ → それを持つ（`live` の中の位置, レーンの中の位置）。位置の昇順に並ぶ。
    `members` はリポジトリ → そのリポジトリのレーンの `live` の中の位置（昇順）。
    """

    live: list[str]
    edges: dict[tuple[str, str], set[tuple[str, str]]]
    keys: list[tuple[Touch, ...]]
    groups: dict[str, list[tuple[int, list[list[LaneRow]]]]]
    holders: dict[int, dict[Any, list[tuple[int, int]]]]
    members: dict[Any, list[int]]


def _by_touches(view: PlanView, lanes: Lanes, name: str) -> dict[tuple[Touch, ...], list[list[LaneRow]]]:
    """レーンの出どころを触る場所の並びでまとめる（並び → 出どころの行の並び）。"""
    by_touches: dict[tuple[Touch, ...], list[list[LaneRow]]] = {}
    for touches, rows in _origins(view, name, lanes[name]).values():
        by_touches.setdefault(touches, []).append(rows)
    return by_touches


def _touch_index(view: PlanView, lanes: Lanes, live: list[str]) -> _TouchIndex:
    """レーンごとに 1 回だけ出どころをまとめ、触る場所の並びに番号を振った索引を作る。

    同じリポジトリのレーンが 1 つしか無いレーンは、組にならないので索引に入れない。
    """
    repo_of = {name: view.lane_repo(name) for name in live}
    shared = collections.Counter(repo_of.values())
    ids: dict[tuple[Touch, ...], int] = {}
    index = _TouchIndex(live, _order_graph(view, lanes), [], {}, {}, {})
    for pos, name in enumerate(live):
        repo = repo_of[name]
        if shared[repo] < 2:
            continue
        index.members.setdefault(repo, []).append(pos)
        index.groups[name] = [(ids.setdefault(t, len(ids)), origins) for t, origins in _by_touches(view, lanes, name).items()]
        for xi, (x, _) in enumerate(index.groups[name]):
            index.holders.setdefault(x, {}).setdefault(repo, []).append((pos, xi))
    index.keys = list(ids)
    return index


def _later_ids(index: _TouchIndex, x: int) -> list[int]:
    """並び x と組になり得る後の並び: 各リポジトリで、x を持つ最初のレーンより後のレーンが持つ並び（重複は 1 つ）。"""
    later = (pb for repo, firsts in index.holders[x].items() for pb in index.members[repo] if pb > firsts[0][0])
    return list(dict.fromkeys(yy for pb in later for yy, _ in index.groups[index.live[pb]]))


def _lane_pair_errors(
    index: _TouchIndex, first: tuple[int, int], second: tuple[int, int], hits: list[str]
) -> list[tuple[tuple[int, int, int, int], str]]:
    """レーンの組（先の（位置, 並びの位置）, 後の（位置, 並びの位置））の触る場所の並びの組で、同時に動き得る行の誤りを 1 件にする。

    行の組は出どころの組（作業の組）ごとに ` / ` で区切って並べ、重なるパスの一覧は 1 回だけ載せる。
    """
    (pa, xi), (pb, yi) = first, second
    a, b = index.live[pa], index.live[pb]
    pairs = itertools.product(index.groups[a][xi][1], index.groups[b][yi][1])
    found = [", ".join(rows) for rows in (_concurrent_pairs(index.edges, a, xs, b, ys) for xs, ys in pairs) if rows]
    if not found:
        return []
    return [((pa, pb, xi, yi), f"同時に動き得る行 {' / '.join(found)} の触る場所が重なる（I13）: {', '.join(hits)}")]


def _id_pair_errors(index: _TouchIndex, x: int, y: int, hits: list[str]) -> list[tuple[tuple[int, int, int, int], str]]:
    """重なった並びの組 (x, y) について、リポジトリごとにその組を持つレーンの組を列挙して結果を当てる。

    結果を当てるのは同じリポジトリのレーンの組だけで、別のリポジトリの組は走査しない。
    """
    found = []
    for repo, firsts in index.holders[x].items():
        if repo not in index.holders[y]:
            continue
        for first, second in itertools.product(firsts, index.holders[y][repo]):
            if first[0] < second[0]:
                found.extend(_lane_pair_errors(index, first, second, hits))
    return found


def _touch_errors(view: PlanView, lanes: Lanes, live: list[str]) -> list[str]:
    """同時に動き得る行の組（前後の鎖が無い別のレーンの行どうし）の間で、触る場所が重なる組（I13）。

    レーンごとに 1 回だけ、出どころを触る場所の並びでまとめ、触る場所の並びに番号を振る（リポジトリをまたいで共有する）。
    並びの番号とリポジトリごとに、それを持つレーン（`live` の中の位置, レーンの中の位置）を引けるようにする（`_touch_index`）。
    触る場所の重なりは、触る場所の並びの組（先のレーンの並び, 後のレーンの並び）ごとに計画全体で 1 回だけ比べ、
    重なった組についてだけ、リポジトリごとにその組を持つレーンの組を列挙して結果を当てる（別のリポジトリの組は走査しない）。
    比べた結果は保持せず、次の組へ進む前に捨てる。レーンの組の一覧は展開して持たない。
    重なった組の行だけで同時に動き得るかを調べ、誤りはレーンの組と並びの組ごとに 1 件にする。行の組は出どころの組ごとに
    分けて並べ、重なるパスの一覧はその 1 件に 1 回だけ載せる（同じ一覧を出どころの組ごとに繰り返さない）。
    誤りはレーンの組・並びの組の順に並べ直して返す（#4550）。
    """
    index = _touch_index(view, lanes, live)
    found: list[tuple[tuple[int, int, int, int], str]] = []
    for x in index.holders:
        for y in _later_ids(index, x):
            hits = _touch_hits(index.keys[x], index.keys[y])
            if hits:
                found.extend(_id_pair_errors(index, x, y, hits))
    return [err for _, err in sorted(found)]


def plan_errors(view: PlanView, lanes: Lanes) -> list[str]:
    """計画の決まりに当たる箇所の一覧（I13・I19・I21 と after の先）。空なら通る。"""
    live = _live_lanes(view, lanes)
    return _after_errors(view, lanes) + _issue_errors(view, lanes, live) + _touch_errors(view, lanes, live)


def _referenced(view: PlanView, lane: str) -> set[str]:
    """別のレーンの after が指す、このレーンの行のキー。"""
    refs = (_target(a) for s in view.lanes.values() if s.name != lane for a in s.after)
    return {row for name, row in refs if name == lane and row is not None}


def _first_open(rows: list[LaneRow]) -> int:
    """書き換えてよい位置の先頭（実行中と完了と中止の行の後ろ）。"""
    done = [i for i, r in enumerate(rows) if r.state != PENDING]
    return done[-1] + 1 if done else 0


def change_errors(view: PlanView, rows: list[LaneRow], lane: str, draft: model.EventDraft) -> list[str]:
    """レーンの中の組み換え 1 件が、行の位置（I12a）と別のレーンの after が指す行（I18）を守るか。"""
    index = draft.payload.get("index") if draft.payload else None
    keys = [r.key for r in rows]
    errs = []
    if draft.kind in ("row_added", "row_moved") and index is not None and index < _first_open(rows):
        errs.append(f"レーン {lane} の位置 {index} は実行中か終わった行より前で、行の位置を書き換える（I12a）")
    if draft.row_key in _referenced(view, lane):
        moved_back = draft.kind == "row_moved" and (index is None or index > keys.index(draft.row_key))
        if draft.kind == "row_cancelled" or moved_back:
            errs.append(f"行 {lane}/{draft.row_key} は別のレーンの after が指していて、消せず後ろへも回せない（I18）")
    return errs


def next_row(view: PlanView, lanes: Lanes, lane: str) -> Optional[dict[str, Any]]:
    """レーンの次に始める行（最初の未着手の行）と、満たされていない after。無ければ None。

    スプリントの行は `after` を見ずに始まる（`after` は実装のフェーズを始める条件。`implementation_wait`）ので、
    `waiting_after` は常に空である。開発ループの行は `after` を満たすまで始まらない（#4050）。
    """
    rows = _rows_of(lanes, lane)
    if any(r.state == RUNNING for r in rows):
        return None
    pending = [r for r in rows if r.state == PENDING]
    if not pending:
        return None
    row = pending[0]
    sprint = row.input.get("kind") == "sprint"
    waiting = [] if sprint else implementation_wait(view, lanes, lane, row.key)
    return {"lane": lane, "row": row.key, "input": row.input, "waiting_after": waiting}


def _after_depth(view: PlanView) -> dict[str, int]:
    """レーンの `after` の辺の深さ（起点の無いレーンが 0）。輪があっても止まる（輪は書き込みの検査 I21 が断る）。"""
    depth: dict[str, int] = {}

    def walk(name: str, seen: frozenset[str]) -> int:
        if name in depth:
            return depth[name]
        if name in seen or name not in view.lanes:
            return -1
        got = 1 + max((walk(_target(a)[0], seen | {name}) for a in view.lanes[name].after), default=-1)
        depth[name] = got
        return got

    for name in view.lanes:
        walk(name, frozenset())
    return depth


def _source_pending(ref: str, lanes: Lanes) -> bool:
    """`after` の 1 つが指す起点に、まだ始めていない行が残るか。"""
    lane, row = _target(ref)
    return any(r.state == PENDING for r in _rows_matching(_rows_of(lanes, lane), row))


def wakeable_lanes(view: PlanView, lanes: Lanes, free: Optional[int] = None) -> list[tuple[str, str]]:
    """始めてよい未着手の行を持つレーンを（レーン, 行のキー）で、`after` の起点が先に来る順（同じ順位は計画の並び）で返す。

    待つ行は席を返さないので、`after` の起点に未着手の行が残るスプリントの行は、マシンの空き `free` が 2 以上のときだけ返す
    （起点が始めるスロットを 1 つ残す）。`free` が None の呼び手は空きで絞らない（#4050 の決定 15）。
    """
    if view.state != RUNNING:
        return []
    depth = _after_depth(view)
    names = sorted(view.lanes, key=lambda n: depth[n])
    found = [n for n in (next_row(view, lanes, name) for name in names) if n is not None and not n["waiting_after"]]
    if free is not None and free < 2:
        found = [n for n in found if not any(_source_pending(a, lanes) for a in view.lanes[n["lane"]].after)]
    return [(n["lane"], n["row"]) for n in found]


def plan_complete(view: PlanView, lanes: Lanes, require_final: bool = False) -> bool:
    """計画を完了にしてよいか（I16）: 全レーンの行が完了か中止で、回答していないリクエストが無い。

    重なりの知らせ（`touches_overlap`）は開いていても数えない（#4295 の決定 7）。`require_final` なら、始まったスプリントの
    行すべての最後の観測を比べ終えていることを足す（I6）。
    """
    rows = [r for name in view.lanes for r in _rows_of(lanes, name)]
    if not all(r.state in DONE_STATES for r in rows):
        return False
    if any(r.body.get("kind") != TOUCHES_OVERLAP for r in view.open_requests()):
        return False
    return not require_final or _observed_to_the_end(view, lanes)


def seq_of(seen: Mapping[str, int], machine_id: str) -> int:
    """ステートマシンの比べ終えた事象の番号（まだ比べていなければ 0）。"""
    return seen[machine_id] if machine_id in seen else 0


def final_seq(view: PlanView, lane: str, row: str) -> Optional[int]:
    """行の最後の観測の事象の番号（無ければ None）。"""
    got = view.touches.get((lane, row))
    return None if got is None else got.final_seq


def _observed_to_the_end(view: PlanView, lanes: Lanes) -> bool:
    """最後の観測がそろい、ほかの計画を読み直した比較がそこまで比べ終え、比べ損ねた計画を待たなくてよいか。"""
    finals = [
        final_seq(view, name, r.key)
        for name in view.lanes
        for r in _rows_of(lanes, name)
        if r.input.get("kind") == "sprint" and r.started_seq > 0
    ]
    if any(f is None for f in finals):
        return False
    if finals and seq_of(view.fresh_seen, view.machine_id) < max(f for f in finals if f is not None):
        return False
    if not view.owed:
        return True
    attempts = int(limits.value(TOUCHES, "attempts"))
    return all(o[FAILURES] >= attempts and (o["skipped"] == 0 or "final_tried" in o) for o in view.owed.values())


def observation_urgent(view: PlanView, lanes: Lanes) -> bool:
    """触る場所の観測を、観測の間隔を待たずに読み直しのたびに打つか（#4295）。

    観測だけが先へ進める次のどれかがある間は真: 設計の記録か比較を待つ待ちの行・終わって最後の観測の無いスプリントの行・
    全行が終わった後の、完了に要る比較の残り。設計の記録を待つ行でも、取得の失敗が上限に届いた行は数えない。
    """
    rows = [(name, r) for name in view.lanes for r in _rows_of(lanes, name)]
    attempts = int(limits.value(TOUCHES, "attempts"))

    def waiting(name: str, row: LaneRow) -> set[str]:
        waits = {"touches_design", "touches_compare"} & set(touches_wait(view, lanes, name, row.key))
        held = view.retries.get((name, row.key, "design"))
        return waits - {"touches_design"} if held is not None and held[0] >= attempts else waits

    if any(r.holding and waiting(name, r) for name, r in rows):
        return True
    if any(
        r.input.get("kind") == "sprint" and r.started_seq > 0 and r.state in DONE_STATES and final_seq(view, name, r.key) is None
        for name, r in rows
    ):
        return True
    return all(r.state in DONE_STATES for _, r in rows) and not _observed_to_the_end(view, lanes)


def lane_state(view: PlanView, lanes: Lanes, lane: str) -> str:
    """レーンの状態（持たずに行から出す）: 実行中・未着手・after 待ち・完了・中止。"""
    rows = _rows_of(lanes, lane)
    if any(r.state == RUNNING for r in rows):
        return RUNNING
    nxt = next_row(view, lanes, lane)
    if nxt is not None:
        return WAITING_AFTER if nxt["waiting_after"] else PENDING
    return COMPLETED if any(r.state == COMPLETED for r in rows) else CANCELLED


# --- フェーズの排他（#4050） ---------------------------------------------------------------------------


def phase_of(row: LaneRow) -> Optional[str]:
    """行が占めるフェーズ。実行中で、最後の `row_entered` が最後の `row_held` より新しければそのフェーズ（I14）。"""
    if row.state != RUNNING or row.entered_seq <= row.held_seq:
        return None
    return row.phase


def occupants(view: PlanView, lanes: Lanes, lane: str, phase: str) -> list[str]:
    """同じリポジトリの別のレーンで、`phase` を占める実行中のスプリントの行（`<レーン>/<行>`）。開発ループの行は数えない。"""
    return [
        f"{name}/{r.key}"
        for name in view.lanes
        if name != lane and _same_repo(view, name, lane)
        for r in _rows_of(lanes, name)
        if r.input.get("kind") != "loop" and phase_of(r) == phase
    ]


def registered_phases() -> set[str]:
    """登録したパスの重なりで排他するフェーズ（確定仕様化）の id。入る前に登録が要る。"""
    return {p.id for p in definition.load_phases().values() if p.registered}


def spec_overlaps(view: PlanView, lanes: Lanes, lane: str, paths: Optional[Sequence[str]]) -> list[str]:
    """確定仕様化を占める別のレーンの行のうち、登録したパスが `paths` と重なる行（`touch_hit` の規則）。`paths` が空か None なら空。"""
    if paths is None:
        return []
    taken = {o for phase in registered_phases() for o in occupants(view, lanes, lane, phase)}
    return [
        f"{name}/{r.key}"
        for name in view.lanes
        for r in _rows_of(lanes, name)
        if f"{name}/{r.key}" in taken and any(touch_hit(p, q) for p in paths for q in r.spec_paths)
    ]


def implementation_wait(view: PlanView, lanes: Lanes, lane: str, key: str) -> list[str]:
    """実装のフェーズに入る前に待つ先: レーンの `after` のうち満たしていない値を設定の順に返し（#4050 の決定 2）、後ろに
    触る場所の待ち（`touches_wait`）を足す（#4295）。"""
    return [a for a in view.lanes[lane].after if not after_met(a, lanes)] + touches_wait(view, lanes, lane, key)


def _has_released_end(view: PlanView, notice: Mapping[str, Any]) -> bool:
    """重なりの知らせの端（自分の計画の行）に、比較から外した作業があるか（#4304 の I6）。"""
    other = notice["with"]
    ends = {(notice["lane"], notice["row"])}
    if other["plan"] == view.name:
        ends.add((other["lane"], other["row"]))
    return bool(view.released & ends)


def _notice_waits(view: PlanView, lane: str, key: str) -> list[str]:
    """行 `key` を待たせる、設計で確定した値どうしの重なりの開いた知らせ（`touches_overlap:<リクエストのキー>`）。"""
    waits: list[str] = []
    for request in view.open_requests():
        body = request.body
        if body.get("kind") != TOUCHES_OVERLAP or not body.get("design_files"):
            continue
        other = body["with"]
        if _has_released_end(view, body):
            continue
        mine = (body["lane"], body["row"]) == (lane, key)
        theirs = (other["plan"], other["lane"], other["row"]) == (view.name, lane, key)
        if mine or theirs:
            waits.append(f"{TOUCHES_OVERLAP}:{request.key}")
    return waits


def touches_wait(view: PlanView, lanes: Lanes, lane: str, key: str) -> list[str]:
    """行 `key` が実装のフェーズに入る前に触る場所のために待つ先（#4295 の I8・決定 3）。空なら待たない。

    `touches_design`（設計の記録が無い・開き直しで設計 PR が作り直された）、`touches_compare`（自分の比較が記録に届いて
    いない）、`touches_overlap:<リクエストのキー>`（設計で確定した値どうしの重なりの知らせが開いている）。
    """
    row = next((r for r in _rows_of(lanes, lane) if r.key == key), None)
    if row is None:
        return []
    waits: list[str] = []
    got = view.touches.get((lane, key))
    if _uses_design_touches(view, lane, row):
        if got is None or got.design_seq == 0:
            waits.append("touches_design")
        else:
            current = view.current_design_prs
            if (lane, key) in current and current[(lane, key)] != got.design_pr:
                waits.append("touches_design")
            if seq_of(view.seen, view.machine_id) < got.design_seq:
                waits.append("touches_compare")
    return waits + _notice_waits(view, lane, key)


PhaseWait = Callable[[PlanView, Lanes, str, LaneRow, str, Optional[tuple[str, ...]]], list[str]]


# 排他の規則（phases.json の exclusion）→ 待つ先を求める判定。表に無い規則（none・organizer_batch）は待たない
EXCLUSION_WAITS: dict[str, PhaseWait] = {
    stages.AFTER_TOUCHES: lambda view, lanes, lane, row, _phase, _paths: implementation_wait(view, lanes, lane, row.key),
    stages.REGISTERED_PATHS: lambda view, lanes, lane, _row, _phase, paths: spec_overlaps(view, lanes, lane, paths),
}


def phase_wait(view: PlanView, lanes: Lanes, lane: str, row: LaneRow, phase: str, paths: Optional[tuple[str, ...]]) -> list[str]:
    """行が `phase` に入る前に待つ先。フェーズの表の排他の規則から判定を引く。空なら入ってよい。"""
    rule = definition.load_phases()[phase].exclusion
    return EXCLUSION_WAITS[rule](view, lanes, lane, row, phase, paths) if rule in EXCLUSION_WAITS else []


def held_waits(view: PlanView, lanes: Lanes, lane: str, row: LaneRow) -> dict[str, list[str]]:
    """待ちの行が待ったフェーズのそれぞれで、保存した登録のまま求め直した待つ先（フェーズ → 待つ先）。"""
    return {p: phase_wait(view, lanes, lane, row, p, row.held_paths) for p in row.held_phase}


# --- 変えたファイルと触る場所の重なり（#4295） ---------------------------------------------------------


class RowRef(NamedTuple):
    """行の指し方。`plan` は計画のステートマシンの ID。"""

    plan: str
    lane: str
    row: str


@dataclasses.dataclass(frozen=True)
class PlanSide:
    """重なりを比べる片方の計画。`repos` はレーン → `<所有者>/<リポジトリ>`（無いレーンは `lane_repo` を使う）。"""

    view: PlanView
    lanes: Lanes
    repos: Mapping[str, str] = dataclasses.field(default_factory=dict)
    # 読んだ時点の、計画とレーンのステートマシンの最後の事象の番号
    seqs: Mapping[str, int] = dataclasses.field(default_factory=dict)

    def repo_of(self, lane: str) -> Optional[str]:
        return self.repos[lane] if lane in self.repos else self.view.lane_repo(lane)


class Overlap(NamedTuple):
    """重なった組。`files` は重なったファイルの表示の値、`scope_files` はそのうち触る場所どうしで当たった分
    （`{"label", "own", "other"}`。own は `own` の行の値、other は相手の行の値）。"""

    own: RowRef
    other: RowRef
    files: tuple[str, ...]
    scope_files: tuple[dict[str, str], ...] = ()


def _trimmed(value: str) -> str:
    return queue_decide._norm(value).rstrip("/")


def _shown_value(a: Touch, b: Touch) -> str:
    """重なった 2 つの値の表示の値（向きに依らない）。"""
    literals = [queue_decide._norm(t.value) for t in (a, b) if t.literal]
    if literals:
        return max(literals, key=lambda v: (not v.endswith("/"), len(v)))
    x, y = _trimmed(a.value), _trimmed(b.value)
    gx, gy = _literal_prefix(x) is not None, _literal_prefix(y) is not None
    if not gx and not gy:
        return max((x, y), key=len)
    if gx != gy:
        plain, raw, pattern = (y, b.value, x) if gx else (x, a.value, y)
        if not raw.endswith("/") and fnmatch.fnmatch(plain, pattern):
            return plain
    return " & ".join(sorted((a.value, b.value)))


@dataclasses.dataclass(frozen=True)
class _Side:
    ref: RowRef
    row: LaneRow
    repo: Optional[str]
    scope: tuple[Touch, ...]
    changed: tuple[Touch, ...]
    unsettled: bool
    final: Optional[int]


def _sides(side: PlanSide) -> list[_Side]:
    out = []
    for name in side.view.lanes:
        for row in _rows_of(side.lanes, name):
            # PR をマージした作業は、終わっていてもいなくても比べない（#4304 の I6）
            if (name, row.key) in side.view.released:
                continue
            got = side.view.touches.get((name, row.key))
            changed = () if got is None else tuple(Touch(f, True) for f in sorted(got.changed))
            ref = RowRef(side.view.machine_id, name, row.key)
            unsettled = touches_unsettled(side.view, name, row)
            final = None if got is None else got.final_seq
            out.append(_Side(ref, row, side.repo_of(name), row_scope(side.view, name, row), changed, unsettled, final))
    return out


def _retained(own: PlanView, done: _Side, other: _Side) -> bool:
    """終わった行 `done` を、行 `other` と比べる相手に残すか（比べる側の計画は `own`）。"""
    if done.row.input.get("kind") != "sprint" or done.row.started_at is None or done.row.ended_at is None:
        return False
    if other.row.started_at is None or other.row.started_at > done.row.ended_at:
        return False
    if done.final is None or seq_of(own.seen, done.ref.plan) < done.final:
        return True
    if done.ref.plan == own.machine_id:
        # 自分の計画の行: 最後の差分を、ほかの計画を読み直した比較が比べ終えるまで残す
        crosses = other.ref.plan != own.machine_id
        return crosses and (seq_of(own.fresh_seen, own.machine_id) < done.final or other.ref.plan in own.owed)
    if done.ref.plan in own.owed:
        return True
    mine = other.final
    return other.row.live or mine is None or seq_of(own.fresh_seen, own.machine_id) < mine


def _comparable(own: PlanView, x: _Side, y: _Side) -> bool:
    """2 つの行を比べる相手どうしにするか（同じ時間帯に動き得るか）。"""
    same = x.ref.plan == y.ref.plan
    for a, b in ((x, y), (y, x)):
        if a.row.live:
            # 別の計画の行は実行中になって初めて相手になる
            if not same and a.ref.plan != own.machine_id and a.row.state != RUNNING:
                return False
        elif not _retained(own, a, b):
            return False
    return True


def _hits(x: _Side, y: _Side) -> tuple[list[str], list[dict[str, str]]]:
    """2 つの行の重なったファイルと、触る場所どうしで当たった分。"""
    files: set[str] = set()
    for changed, against in ((x.changed, (*y.scope, *y.changed)), (y.changed, x.scope)):
        files.update(_shown_value(c, t) for c, t in itertools.product(changed, against) if touches_meet(t, c))
    scoped: dict[tuple[str, str, str], dict[str, str]] = {}
    if not x.unsettled and not y.unsettled:
        for s, t in itertools.product(x.scope, y.scope):
            if touches_meet(s, t):
                label = _shown_value(s, t)
                scoped[(label, s.value, t.value)] = {"label": label, "own": s.value, "other": t.value}
    files.update(label for label, _, _ in scoped)
    return sorted(files), [scoped[k] for k in sorted(scoped)]


def still_retained(own: PlanSide, peer: PlanSide) -> bool:
    """完了した計画 `peer` の行が、まだ自分の計画の行の比べる相手に残るか（#4295）。"""
    mine = _sides(own)
    return any(_retained(own.view, done, other) for done, other in itertools.product(_sides(peer), mine))


def overlap_pairs(own: PlanSide, others: Sequence[PlanSide], dirty: Collection[RowRef]) -> list[Overlap]:
    """比べ直す行（`dirty`）を含む組の重なり（設計の「重なりの知らせの組の規則」）。重なりの無い組は返さない。

    同じ計画の組は、前後の鎖の無い別のレーンの行どうしで、レーンの名前の辞書順で先の行を自分の行にする。
    """
    mine = _sides(own)
    found: list[Overlap] = []

    def add(x: _Side, y: _Side) -> None:
        if x.repo != y.repo or (x.ref not in dirty and y.ref not in dirty) or not _comparable(own.view, x, y):
            return
        files, scoped = _hits(x, y)
        if files:
            found.append(Overlap(x.ref, y.ref, tuple(files), tuple(scoped)))

    edges = _order_graph(own.view, own.lanes)
    for x, y in itertools.combinations(sorted(mine, key=lambda s: (s.ref.lane, s.ref.row)), 2):
        if x.ref.lane != y.ref.lane and _concurrent(edges, (x.ref.lane, x.ref.row), (y.ref.lane, y.ref.row)):
            add(x, y)
    for peer in others:
        for x, y in itertools.product(mine, _sides(peer)):
            add(x, y)
    return found


def ordered_since(view: PlanView, lanes: Lanes, a: RowRef, b: RowRef, seq: int) -> bool:
    """事象 `seq` より後の `after` の変更を順に当て、途中で 2 つの行の間に前後の鎖があったか。別の計画の組は偽。"""
    if a.plan != view.machine_id or b.plan != view.machine_id:
        return False
    changes = [c for c in view.scope_log if c.row is None and c.after is not None and c.lane in view.lanes]
    after = {c.lane: c.after for c in changes if c.seq <= seq}

    def ordered() -> bool:
        specs = {n: dataclasses.replace(s, after=after[n] if n in after else ()) for n, s in view.lanes.items()}
        edges = _order_graph(dataclasses.replace(view, lanes=specs), lanes)
        return not _concurrent(edges, (a.lane, a.row), (b.lane, b.row))

    for change in changes:
        if change.seq > seq:
            after[change.lane] = change.after
            if ordered():
                return True
    return False
