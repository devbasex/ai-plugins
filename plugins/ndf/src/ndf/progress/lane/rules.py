"""計画の決まり（#3097）: レーンをまたぐ制約（I13・I18・I19・I21・I12a）と、次に始める行・レーンの状態の判定。

どれも計画のステートマシンとレーンのステートマシンの畳み込み（`ndf.progress.lane.types`）を受ける純粋な関数で、DB を読まない。
"""

from __future__ import annotations

import fnmatch
import collections
import dataclasses
import graphlib
import itertools
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Optional

from ndf.progress import definition, model, stages
from ndf.progress.lane.types import CANCELLED, COMPLETED, DONE_STATES, PENDING, RUNNING, WAITING_AFTER, Lanes, LaneRow, LaneSpec, PlanView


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


# 触る場所の重なりの知らせ（計画のリクエストの中身の kind。開く実装は #4295）と、既定の順序の結果の語（#4304 の決定 10）
TOUCHES_OVERLAP = "touches_overlap"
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

    読むのは `lanes`（重なった 2 つのレーン）・`rows`（それぞれの行）・`reorderable`（`after` が効くレーン）だけである。
    片方だけが実装のフェーズに入っていれば入っていない側を、そうでなければレーンの名前の辞書順で後の側を後にする。
    後にする側が `reorderable` に無ければ先と後を入れ替える。足せなければ `base_sync`、足すと輪になれば `cycle`。
    """
    reorderable = set(notice["reorderable"]) if "reorderable" in notice else set()
    pair = sorted(zip(notice["lanes"], notice["rows"]))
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


def _touch_hits(xs: tuple[str, ...], ys: tuple[str, ...]) -> list[str]:
    """2 つの触る場所の並びの重なる組。"""
    return sorted({f"{x}・{y}" for x, y in itertools.product(xs, ys) if touch_hit(x, y)})


def row_touches(spec: LaneSpec, row: LaneRow) -> tuple[str, ...]:
    """行の触る場所。作業から作った行は作業の触る場所、それ以外の行はレーンの `touches`（#4550）。"""
    return row.touches if row.work is not None and row.touches is not None else spec.touches


def _origins(
    name: str, spec: LaneSpec, rows: list[LaneRow], released: frozenset[tuple[str, str]] = frozenset()
) -> dict[tuple[str, ...], tuple[tuple[str, ...], list[LaneRow]]]:
    """レーンの終わっていない行を、触る場所の出どころのキーでまとめる（キー → 触る場所と行の並び）。

    作業から作った行のキーは（レーン, 作業の名前）、それ以外の行はレーンの `touches` を共有するので（レーン,）。
    触る場所を外した行（`released` の（レーン, 行）。PR をマージした作業。#4304 の I6）は比較に入れない。
    """
    found: dict[tuple[str, ...], tuple[tuple[str, ...], list[LaneRow]]] = {}
    for row in rows:
        if row.live and (name, row.key) not in released:
            key = (name, row.work) if row.work is not None else (name,)
            found.setdefault(key, (row_touches(spec, row), []))[1].append(row)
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
    keys: list[tuple[str, ...]]
    groups: dict[str, list[tuple[int, list[list[LaneRow]]]]]
    holders: dict[int, dict[Any, list[tuple[int, int]]]]
    members: dict[Any, list[int]]


def _by_touches(view: PlanView, lanes: Lanes, name: str) -> dict[tuple[str, ...], list[list[LaneRow]]]:
    """レーンの出どころを触る場所の並びでまとめる（並び → 出どころの行の並び）。"""
    by_touches: dict[tuple[str, ...], list[list[LaneRow]]] = {}
    for touches, rows in _origins(name, view.lanes[name], lanes[name], view.released).values():
        by_touches.setdefault(touches, []).append(rows)
    return by_touches


def _touch_index(view: PlanView, lanes: Lanes, live: list[str]) -> _TouchIndex:
    """レーンごとに 1 回だけ出どころをまとめ、触る場所の並びに番号を振った索引を作る。

    同じリポジトリのレーンが 1 つしか無いレーンは、組にならないので索引に入れない。
    """
    repo_of = {name: view.lane_repo(name) for name in live}
    shared = collections.Counter(repo_of.values())
    ids: dict[tuple[str, ...], int] = {}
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
    waiting = [] if sprint else implementation_wait(view, lanes, lane)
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


def plan_complete(view: PlanView, lanes: Lanes) -> bool:
    """計画を完了にしてよいか（I16）: 全レーンの行が完了か中止で、回答していないリクエストが無い。"""
    rows = [r for name in view.lanes for r in _rows_of(lanes, name)]
    return all(r.state in DONE_STATES for r in rows) and not view.open_requests()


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


def implementation_wait(view: PlanView, lanes: Lanes, lane: str) -> list[str]:
    """実装のフェーズに入る前に待つ先: レーンの `after` のうち満たしていない値を、設定の順に返す（#4050 の決定 2）。"""
    return [a for a in view.lanes[lane].after if not after_met(a, lanes)]


PhaseWait = Callable[[PlanView, Lanes, str, LaneRow, str, Optional[tuple[str, ...]]], list[str]]


# 排他の規則（phases.json の exclusion）→ 待つ先を求める判定。表に無い規則（none・organizer_batch）は待たない
EXCLUSION_WAITS: dict[str, PhaseWait] = {
    stages.AFTER_TOUCHES: lambda view, lanes, lane, _row, _phase, _paths: implementation_wait(view, lanes, lane),
    stages.REGISTERED_PATHS: lambda view, lanes, lane, _row, _phase, paths: spec_overlaps(view, lanes, lane, paths),
}


def phase_wait(view: PlanView, lanes: Lanes, lane: str, row: LaneRow, phase: str, paths: Optional[tuple[str, ...]]) -> list[str]:
    """行が `phase` に入る前に待つ先。フェーズの表の排他の規則から判定を引く。空なら入ってよい。"""
    rule = definition.load_phases()[phase].exclusion
    return EXCLUSION_WAITS[rule](view, lanes, lane, row, phase, paths) if rule in EXCLUSION_WAITS else []


def held_waits(view: PlanView, lanes: Lanes, lane: str, row: LaneRow) -> dict[str, list[str]]:
    """待ちの行が待ったフェーズのそれぞれで、保存した登録のまま求め直した待つ先（フェーズ → 待つ先）。"""
    return {p: phase_wait(view, lanes, lane, row, p, row.held_paths) for p in row.held_phase}
