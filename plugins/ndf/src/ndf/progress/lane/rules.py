"""計画の決まり（#3097）: レーンをまたぐ制約（I13・I18・I19・I21・I12a）と、次に始める行・レーンの状態の判定。

どれも計画のステートマシンとレーンのステートマシンの畳み込み（`ndf.progress.lane.types`）を受ける純粋な関数で、DB を読まない。
"""

from __future__ import annotations

import fnmatch
import collections
import dataclasses
import graphlib
import itertools
from collections.abc import Mapping
from typing import Any, Optional

from ndf.progress import model
from ndf.progress.lane.types import CANCELLED, COMPLETED, DONE_STATES, PENDING, RUNNING, WAITING_AFTER, Lanes, LaneRow, LaneSpec, PlanView


def _rows_of(lanes: Lanes, name: str) -> list[LaneRow]:
    """レーンの行（計画に無いレーンなら空）。"""
    return list(lanes[name]) if name in lanes else []


def _next_of(edges: Mapping[tuple[str, str], set[tuple[str, str]]], node: tuple[str, str]) -> set[tuple[str, str]]:
    return edges[node] if node in edges else set()


def _target(ref: str) -> tuple[str, Optional[str]]:
    lane, _, row = ref.partition("/")
    return lane, (row if row else None)  # noqa: NDF501 ファイル: 計画の参照に行の名前が無ければレーン全体を指す


def after_met(ref: str, lanes: Lanes) -> bool:
    """`after` の 1 つが満たされたか。行なら完了か中止、レーンなら全行が完了か中止。"""
    lane, row = _target(ref)
    rows = [r for r in _rows_of(lanes, lane) if row is None or r.key == row]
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


def _after_sources(ref: str, lanes: Lanes, started: bool) -> list[tuple[str, str]]:
    """`after` の 1 つが指す起点の行。行の指定ならその行、レーンならその末尾の行。

    レーン全体を指す `after` の後続が既に始まっていれば、後続より前にあるのは始まった時点で終わっていた行
    （未着手でない行の末尾）だけで、後から足した未着手の行は後続の始まった行の前に無い。レーンに行が無ければ空。
    """
    lane, row = _target(ref)
    if row is not None:
        return [(lane, row)]
    rows = _rows_of(lanes, lane)
    if started:
        rows = [r for r in rows if r.state != PENDING]
    return [(lane, rows[-1].key)] if rows else []


def _order_graph(view: PlanView, lanes: Lanes) -> dict[tuple[str, str], set[tuple[str, str]]]:
    """行の前後の鎖（レーンの中の並びと after）。辺は前の行 → 後の行。

    後続のレーンが既に始まっていれば、レーン全体を指す `after` の辺は実際の開始の前後で引く。始まった行へは
    始まった時点で終わっていた起点の行から、まだ始まっていない行（最初の未着手の行）へは起点の末尾の行から引く
    （未着手の行は `after` の全行が終わるまで始まらない。`next_row`）。
    """
    edges: dict[tuple[str, str], set[tuple[str, str]]] = {}
    for name, rows in lanes.items():
        nodes = [(name, r.key) for r in rows]
        for a, b in itertools.pairwise(nodes):
            edges.setdefault(a, set()).add(b)
        spec = view.lanes.get(name)
        if not nodes or spec is None:
            continue
        started = rows[0].state != PENDING
        pending = next(((name, r.key) for r in rows if r.state == PENDING), None)
        for ref in spec.after:
            _link(edges, _after_sources(ref, lanes, started), nodes[0])
            if started and pending is not None:
                _link(edges, _after_sources(ref, lanes, False), pending)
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


def _row_touches(spec: LaneSpec, row: LaneRow) -> tuple[str, ...]:
    """行の触る場所。作業から作った行は作業の触る場所、それ以外の行はレーンの `touches`（#4550）。"""
    return row.touches if row.work is not None and row.touches is not None else spec.touches


def _origins(name: str, spec: LaneSpec, rows: list[LaneRow]) -> dict[tuple[str, ...], tuple[tuple[str, ...], list[LaneRow]]]:
    """レーンの終わっていない行を、触る場所の出どころのキーでまとめる（キー → 触る場所と行の並び）。

    作業から作った行のキーは（レーン, 作業の名前）、それ以外の行はレーンの `touches` を共有するので（レーン,）。
    """
    found: dict[tuple[str, ...], tuple[tuple[str, ...], list[LaneRow]]] = {}
    for row in rows:
        if row.live:
            key = (name, row.work) if row.work is not None else (name,)
            found.setdefault(key, (_row_touches(spec, row), []))[1].append(row)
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
    for touches, rows in _origins(name, view.lanes[name], lanes[name]).values():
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
    """レーンの次に始める行（最初の未着手の行）と、満たされていない after。無ければ None。"""
    rows = _rows_of(lanes, lane)
    if any(r.state == RUNNING for r in rows):
        return None
    pending = [r for r in rows if r.state == PENDING]
    if not pending:
        return None
    row = pending[0]
    waiting = [a for a in view.lanes[lane].after if not after_met(a, lanes)]
    return {"lane": lane, "row": row.key, "input": row.input, "waiting_after": waiting}


def wakeable_lanes(view: PlanView, lanes: Lanes) -> list[tuple[str, str]]:
    """実行中の行が無く、after を満たす未着手の行があるレーンを（レーン, 行のキー）で、計画の並びの順に返す。"""
    if view.state != RUNNING:
        return []
    found = (next_row(view, lanes, name) for name in view.lanes)
    return [(n["lane"], n["row"]) for n in found if n is not None and not n["waiting_after"]]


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
