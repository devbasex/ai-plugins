"""計画の決まり（#3097）: レーンをまたぐ制約（I13・I18・I19・I21・I12a）と触る場所の重なりの判定。次に始める行・レーンの状態・待ちの判定は `lane.waits` にある。

どれも計画のステートマシンとレーンのステートマシンの畳み込み（`ndf.progress.lane.types`）を受ける純粋な関数で、DB を読まない。
"""

from __future__ import annotations

import collections
import dataclasses
import fnmatch
import graphlib
import itertools
from collections.abc import Collection, Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf.contracts import limits
from ndf.core.plan import queue_decide
from ndf.progress import model, stages
from ndf.progress.store import TOUCHES
from ndf.progress.lane.merge_files import MergeFiles
from ndf.progress.lane.types import (
    DONE_STATES,
    FAILURES,
    PENDING,
    RUNNING,
    TOUCHES_OVERLAP,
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


def find_row(lanes: Lanes, name: str, key: str) -> Optional[LaneRow]:
    """レーン `name` の行のうちキーが `key` のもの（無ければ None）。"""
    return next((r for r in _rows_of(lanes, name) if r.key == key), None)


def _next_of(edges: Mapping[tuple[str, str], set[tuple[str, str]]], node: tuple[str, str]) -> set[tuple[str, str]]:
    return edges[node] if node in edges else set()


def target(ref: str) -> tuple[str, Optional[str]]:
    lane, _, row = ref.partition("/")
    return lane, (row if row else None)  # noqa: NDF501 ファイル: 計画の参照に行の名前が無ければレーン全体を指す


def _rows_matching(rows: list[LaneRow], row: Optional[str]) -> list[LaneRow]:
    """`after` の参照が指す行。行の名前（`row`）が無ければレーンの全行。"""
    return [r for r in rows if row is None or r.key == row]


def after_met(ref: str, lanes: Lanes) -> bool:
    """`after` の 1 つが満たされたか。行なら完了か中止、レーンなら全行が完了か中止。"""
    lane, row = target(ref)
    rows = _rows_matching(_rows_of(lanes, lane), row)
    return bool(rows) and all(r.state in DONE_STATES for r in rows)


def _after_errors(view: PlanView, lanes: Lanes) -> list[str]:
    errs = []
    for spec in view.lanes.values():
        for lane, row in map(target, spec.after):
            if lane not in view.lanes or lane == spec.name:
                errs.append(f"レーン {spec.name} の after の先 {lane} が計画に無い")
            elif row is not None and row not in {r.key for r in _rows_of(lanes, lane)}:
                errs.append(f"レーン {spec.name} の after の先 {lane}/{row} がレーンの順番表に無い")
    graph = {s.name: {target(a)[0] for a in s.after} for s in view.lanes.values()}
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


def in_plan_repo(view: PlanView, a: str, b: str) -> bool:
    """2 本のレーンがどちらも計画のリポジトリで動くか。マージで解けるファイルの一覧は計画のリポジトリのものなので、
    `merge_solvable` の `same_repo` にはこの値を渡す（規則は `PlanView.lane_repo`）。
    """
    return view.lane_repo(a) == view.repo and view.lane_repo(b) == view.repo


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
    lane, row = target(ref)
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


# 触る場所の重なりの知らせ（`TOUCHES_OVERLAP`。開くのは `touches_decide`）の、既定の順序の結果の語（#4304 の決定 10）。
# `LISTED` は、設計の重なりがすべてマージで解ける（一覧のファイルだけ）ので `after` を足さずに閉じた結果（#5298 の決定 4）
ORDERED, BASE_SYNC, CYCLE, LISTED = "ordered", "base_sync", "cycle", "listed"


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
    `reorderable` を確かめた後で、設計の重なりがすべてマージで解ける（`design_listed`）なら `after` を足さず `listed` にする（#5298）。
    """
    reorderable = set(notice["reorderable"]) if "reorderable" in notice else set()
    pair = sorted(zip(notice["lanes"], notice["rows"]))
    if not notice.get("design_files") or view.released.intersection(pair):
        return BASE_SYNC, None, None
    if not reorderable or len(pair) != 2:
        return BASE_SYNC, None, None
    if design_listed(view, notice):
        return LISTED, None, None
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


def overlap_path(a: Touch, b: Touch) -> Optional[tuple[str, bool]]:
    """重なった 2 つの値の中身が 1 つのパスに決まるときだけ、（パス, 狭い側がリテラルか）を返す（#5298 の決定 2）。

    狭い側（もう一方に含まれる側）は、リテラルを先に試す（同じパスのリテラルとパターンは、引数の順によらずリテラルを採る）。
    ディレクトリ（`/` で終わる値）と glob のパターンは 1 つのパスを指さない。リテラルの `[`・`*`・`?` はファイル名の一部である。
    """
    for narrow, wide in sorted(((a, b), (b, a)), key=lambda p: not p[0].literal):
        if queue_decide.declares_dir(narrow.value) or (not narrow.literal and _literal_prefix(narrow.value) is not None):
            continue
        path = queue_decide._norm(narrow.value)
        if touches_meet(Touch(path, True), wide):
            return path, narrow.literal
    return None


def merge_solvable(files: MergeFiles, a: Touch, b: Touch, same_repo: bool) -> bool:
    """重なりをマージで解けるものと数えるか。I13・既定の順序・外す判断が同じこの判定を使う（#5298）。

    一覧は計画のリポジトリのものなので、`same_repo`（2 本のレーンがどちらも計画のリポジトリ）でなければ数えない。
    計画に書いた接頭辞はディレクトリかもしれず、否定のパターンのある一覧は下の一部を外せるので、解けると数えない。
    """
    if not same_repo or files.spec is None:
        return False
    found = overlap_path(a, b)
    if found is None:
        return False
    path, literal = found
    return files.matches(path) and (literal or not files.negated)


def pair_solvable(view: PlanView, pair: Mapping[str, Any]) -> bool:
    """重なりの知らせの材料 1 件（`design_pairs` の要素）を、今の一覧で判定し直す。"""
    a, b = (Touch(pair[side]["value"], pair[side]["literal"]) for side in ("a", "b"))
    return merge_solvable(view.merge_files, a, b, pair["same_repo"])


def design_listed(view: PlanView, body: Mapping[str, Any]) -> bool:
    """知らせの設計の重なり（`design_files`）がすべてマージで解けるか（#5298）。

    表示値ごとに、判定の材料（`design_pairs` の同じ `label` の要素）が 1 つ以上あり、すべて `pair_solvable` が真のときだけ真。
    材料の無い表示値と、材料を持たない前の形の知らせは、マージで解けないとして数える。
    """
    if "design_pairs" not in body or "design_files" not in body or not body["design_files"]:
        return False
    by_label: dict[Any, list[Any]] = collections.defaultdict(list)
    for p in body["design_pairs"]:
        by_label[p["label"]].append(p)
    for label in body["design_files"]:
        found = by_label.get(label)
        if not found or not all(pair_solvable(view, p) for p in found):
            return False
    return True


def touch_pairs(xs: Sequence[Touch], ys: Sequence[Touch]) -> list[tuple[Touch, Touch]]:
    """2 つの触る場所の並びの重なる組。"""
    return [(x, y) for x, y in itertools.product(xs, ys) if touches_meet(x, y)]


def _touch_hits(pairs: Sequence[tuple[Touch, Touch]]) -> list[str]:
    """重なる組の、誤りの文に載せる表示。"""
    return sorted({f"{x.value}・{y.value}" for x, y in pairs})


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


def _design_pr_changed(view: PlanView, key: tuple[str, str]) -> bool:
    """行の今の設計 PR（`view.current_design_prs`）が、記録した設計 PR と違うか。項目が無い（文脈を読めなかった・読む
    対象でない）だけなら偽。項目があり値が None（開き直しで文脈から PR 番号が消えた）なら、記録した番号と違うので真。"""
    return key in view.current_design_prs and view.current_design_prs[key] != view.touches[key].design_pr


def design_record_pending(view: PlanView, lane: str, row: LaneRow) -> bool:
    """設計の記録を待つ行か（`touches_wait` の `touches_design`）。設計の値を待つ行か、開き直しで設計 PR が作り直され、
    今の設計 PR（`view.current_design_prs`）が記録した PR と違う行。"""
    if touches_unsettled(view, lane, row):
        return True
    return _uses_design_touches(view, lane, row) and _design_pr_changed(view, (lane, row.key))


def recorded_design_stale(view: PlanView, lane: str, row: LaneRow) -> bool:
    """行の触る場所に使う設計の記録（`row_scope` が使う `_recorded`）が、今の設計 PR と違う PR の記録か。

    実装に入った後で設計を開き直した行も対象にする（`touches_from_design` の有無と設計中かを問わない）。"""
    return _recorded(view, lane, row) is not None and _design_pr_changed(view, (lane, row.key))


def refused_pairs(view: PlanView) -> frozenset[tuple[str, str, str]]:
    """前に断った組（レーン, 行のキー, ref）のうち、その後に判定の入力が変わっていないもの。入力が変わっていれば空（#5298）。
    `Lift` の候補（`lift.lift_candidates`）と、設計 PR を読む行（`lift_rows`）が共用する。"""
    checked = view.checked
    return frozenset(checked.refused) if checked is not None and checked.basis == view.input_seqs else frozenset()


def lift_pairs(view: PlanView, lanes: Lanes) -> list[tuple[str, str, str]]:
    """`Lift` が判定に回す、既定の順序が足した組（レーン, 行のキー, ref）。辞書順。同じ入力で断っておらず
    （`refused_pairs` に無い）、参照先が終わっていない（`after_met` が偽）組。`lift_rows` と `lift._found` が共用する。"""
    refused = refused_pairs(view)
    pairs = sorted((name, p.row, p.ref) for name, spec in view.lanes.items() for p in spec.default_after)
    return [pair for pair in pairs if pair not in refused and not after_met(pair[2], lanes)]


def lift_rows(view: PlanView, lanes: Lanes) -> frozenset[tuple[str, str]]:
    """`Lift` が今の設計 PR と突き合わせる行の（レーン, 行のキー）。判定に回す組（`lift_pairs`）のうち、どちらの行も
    比較から外れていない（`view.released` に無い）組の、触る場所に設計の記録を使う（`_recorded` がある）行。ほかの組は
    `Lift` が設計 PR を見ずに決めるので、文脈を読まない。`view.input_seqs` はレーンの番号を足した後の値を渡す。"""
    return frozenset(end for name, row_key, ref in lift_pairs(view, lanes) for end in _lift_ends(view, lanes, name, row_key, ref))


_PairEnd = tuple[tuple[str, str], Optional[LaneRow]]


def pair_ends(lanes: Lanes, name: str, row_key: str, ref: str) -> Optional[tuple[_PairEnd, _PairEnd]]:
    """組（レーン, 行のキー, ref）の両端の（（レーン, 行のキー）, 行）。後にした側、参照先の順。行が無い端は行が None。
    `ref` が行を指さない（レーン全体を指す）なら None。`_lift_ends` と `lift._lift_basis` が共用する。"""
    other, key = target(ref)
    if key is None:
        return None
    return ((name, row_key), find_row(lanes, name, row_key)), ((other, key), find_row(lanes, other, key))


def _lift_ends(view: PlanView, lanes: Lanes, name: str, row_key: str, ref: str) -> list[tuple[str, str]]:
    """組 1 つの、`lift_rows` に入る行。参照先が終わっていないこと（`after_met` が偽）は `lift_pairs` が済ませている。"""
    ends = pair_ends(lanes, name, row_key, ref)
    if ends is None or any(end in view.released for end, _ in ends):
        return []
    rows = dict(ends)
    return [end for end, row in rows.items() if row is not None and _recorded(view, end[0], row) is not None]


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


def _id_pair_errors(
    index: _TouchIndex, x: int, y: int, pairs: Sequence[tuple[Touch, Touch]], view: PlanView
) -> list[tuple[tuple[int, int, int, int], str]]:
    """重なった並びの組 (x, y) について、リポジトリごとにその組を持つレーンの組を列挙して結果を当てる。

    結果を当てるのは同じリポジトリのレーンの組だけで、別のリポジトリの組は走査しない。
    マージで解ける重なりを除くのは、リポジトリが決まるここである（共有の比較の結果から先に落とすと、同じパスを定義した
    別のリポジトリの組でも重なりが消える。#5298）。除いた後に重なりが残らなければ誤りにしない。
    一覧が空か計画の外のリポジトリでは何も除かないので、判定を打たず、除かない表示を組 (x, y) につき 1 回だけ作って共有する。
    """
    found = []
    whole: Optional[list[str]] = None
    for repo, firsts in index.holders[x].items():
        if repo not in index.holders[y]:
            continue
        if view.merge_files.spec is None or repo != view.repo:
            whole = _touch_hits(pairs) if whole is None else whole
            hits = whole
        else:
            left = [(a, b) for a, b in pairs if not merge_solvable(view.merge_files, a, b, True)]
            if not left:
                continue
            hits = _touch_hits(left)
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
    重なった組のうちマージで解けるもの（`merge_solvable`）はリポジトリごとに除き、残りがあるときだけ、
    その組の行が同時に動き得るかを調べる。誤りはレーンの組と並びの組ごとに 1 件にする。行の組は出どころの組ごとに
    分けて並べ、重なるパスの一覧はその 1 件に 1 回だけ載せる（同じ一覧を出どころの組ごとに繰り返さない）。
    誤りはレーンの組・並びの組の順に並べ直して返す（#4550）。
    """
    index = _touch_index(view, lanes, live)
    found: list[tuple[tuple[int, int, int, int], str]] = []
    for x in index.holders:
        for y in _later_ids(index, x):
            pairs = touch_pairs(index.keys[x], index.keys[y])
            if pairs:
                found.extend(_id_pair_errors(index, x, y, pairs, view))
    return [err for _, err in sorted(found)]


def plan_errors(view: PlanView, lanes: Lanes) -> list[str]:
    """計画の決まりに当たる箇所の一覧（I13・I19・I21 と after の先）。空なら通る。"""
    live = _live_lanes(view, lanes)
    return _after_errors(view, lanes) + _issue_errors(view, lanes, live) + _touch_errors(view, lanes, live)


def _referenced(view: PlanView, lane: str) -> set[str]:
    """別のレーンの after が指す、このレーンの行のキー。"""
    refs = (target(a) for s in view.lanes.values() if s.name != lane for a in s.after)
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
    （`{"label", "own", "other"}`。own は `own` の行の値、other は相手の行の値）。

    `design_pairs` は触る場所どうしの重なりを作った値の組ごとの判定の材料（`{"label", "a", "b", "same_repo"}`。`a`・`b` は
    `{"value", "literal"}`）。表示値が同じでもまとめない（同じ表示値でも組によってマージで解けるかが違う。#5298）。"""

    own: RowRef
    other: RowRef
    files: tuple[str, ...]
    scope_files: tuple[dict[str, str], ...] = ()
    design_pairs: tuple[dict[str, Any], ...] = ()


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


def _touch_item(t: Touch) -> dict[str, Any]:
    return {"value": t.value, "literal": t.literal}


def _hits(x: _Side, y: _Side) -> tuple[list[str], list[dict[str, str]], list[dict[str, Any]]]:
    """2 つの行の重なったファイルと、触る場所どうしで当たった分と、その分を作った値の組（`label`・`a`・`b`）。"""
    files: set[str] = set()
    for changed, against in ((x.changed, (*y.scope, *y.changed)), (y.changed, x.scope)):
        files.update(_shown_value(c, t) for c, t in itertools.product(changed, against) if touches_meet(t, c))
    scoped: dict[tuple[str, str, str], dict[str, str]] = {}
    pairs: dict[tuple[str, Touch, Touch], dict[str, Any]] = {}
    if not x.unsettled and not y.unsettled:
        for s, t in itertools.product(x.scope, y.scope):
            if touches_meet(s, t):
                label = _shown_value(s, t)
                scoped[(label, s.value, t.value)] = {"label": label, "own": s.value, "other": t.value}
                pairs[(label, s, t)] = {"label": label, "a": _touch_item(s), "b": _touch_item(t)}
    files.update(label for label, _, _ in scoped)
    return sorted(files), [scoped[k] for k in sorted(scoped)], [pairs[k] for k in sorted(pairs)]


def still_retained(own: PlanSide, peer: PlanSide) -> bool:
    """完了した計画 `peer` の行が、まだ自分の計画の行の比べる相手に残るか（#4295）。"""
    mine = _sides(own)
    return any(_retained(own.view, done, other) for done, other in itertools.product(_sides(peer), mine))


def overlap_pairs(own: PlanSide, others: Sequence[PlanSide], dirty: Collection[RowRef]) -> list[Overlap]:
    """比べ直す行（`dirty`）を含む組の重なり（設計の「重なりの知らせの組の規則」）。重なりの無い組は返さない。

    同じ計画の組は、前後の鎖の無い別のレーンの行どうしで、レーンの名前の辞書順で先の行を自分の行にする。
    組の判定の材料の `same_repo` は、2 本のレーンがどちらも計画のリポジトリで動くか（それぞれの計画の `lane_repo` が、
    自分の計画の `repo` と等しいか）で、I13 と同じ比べ方にする（#5298 の決定 6）。
    """
    mine = _sides(own)
    found: list[Overlap] = []
    home = own.view.repo

    def add(x: _Side, y: _Side, peer: PlanView) -> None:
        if x.repo != y.repo or (x.ref not in dirty and y.ref not in dirty) or not _comparable(own.view, x, y):
            return
        files, scoped, pairs = _hits(x, y)
        if files:
            same = own.view.lane_repo(x.ref.lane) == home and peer.lane_repo(y.ref.lane) == home
            design = tuple({**p, "same_repo": same} for p in pairs)
            found.append(Overlap(x.ref, y.ref, tuple(files), tuple(scoped), design))

    edges = _order_graph(own.view, own.lanes)
    for x, y in itertools.combinations(sorted(mine, key=lambda s: (s.ref.lane, s.ref.row)), 2):
        if x.ref.lane != y.ref.lane and _concurrent(edges, (x.ref.lane, x.ref.row), (y.ref.lane, y.ref.row)):
            add(x, y, own.view)
    for peer in others:
        for x, y in itertools.product(mine, _sides(peer)):
            add(x, y, peer.view)
    return found


def ordered_since(view: PlanView, lanes: Lanes, a: RowRef, b: RowRef, seq: int) -> bool:
    """事象 `seq` より後の `after` の変更を順に当て、途中で 2 つの行の間に前後の鎖があったか。別の計画の組は偽。

    同じ `batch` を持つ連続した変更（1 回で複数のレーンを変えた操作）はまとめて当て、まとめの後でだけ鎖を調べる。
    操作の中の並びで現れる途中の状態は、利用者の意図に無いため（#5299）。
    """
    if a.plan != view.machine_id or b.plan != view.machine_id:
        return False
    changes = [c for c in view.scope_log if c.row is None and c.after is not None and c.lane in view.lanes]
    after = {c.lane: c.after for c in changes if c.seq <= seq}

    def ordered() -> bool:
        specs = {n: dataclasses.replace(s, after=after[n] if n in after else ()) for n, s in view.lanes.items()}
        edges = _order_graph(dataclasses.replace(view, lanes=specs), lanes)
        return not _concurrent(edges, (a.lane, a.row), (b.lane, b.row))

    # 一括のまとまり: 同じ `batch` の連続した変更は 1 まとまり、`batch` の無い変更は 1 件ずつ（object() は互いに等しくない）
    units = itertools.groupby((c for c in changes if c.seq > seq), key=lambda c: object() if c.batch is None else c.batch)
    for _, unit in units:
        after.update((c.lane, c.after) for c in unit)
        if ordered():
            return True
    return False
