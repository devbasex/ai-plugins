"""既定の順序が足した `after` のうち、外せるものを決める（#5298 の決定 4・決定 5）。

どれも計画のステートマシンとレーンのステートマシンの畳み込みを受ける純粋な関数で、DB を読まない。書き込みは
`ndf.progress.plan.run_order.write_lift` が行う。
"""

from __future__ import annotations

import dataclasses
from typing import NamedTuple, Optional

from ndf.progress.lane import rules
from ndf.progress.lane.types import Lanes, LaneRow, PlanView


class LiftCandidate(NamedTuple):
    """外す候補の組。`lane`・`row` は後にした側のレーンと行のキー、`ref` は足した `after` の値。"""

    lane: str
    row: str
    ref: str


class Lifted(NamedTuple):
    """外すと決めた組。`after` は外した後のレーンの `after`。`listed` は、重なりが残り、すべてマージで解ける（一覧に当たる）
    なら真で、重なりが無くなったなら偽。
    """

    candidate: LiftCandidate
    after: tuple[str, ...]
    listed: bool


class Kept(NamedTuple):
    """外さないと決めた組と、その理由の文。"""

    candidate: LiftCandidate
    reason: str


class LiftDecision(NamedTuple):
    lifted: tuple[Lifted, ...]
    kept: tuple[Kept, ...]


# 外さなかった理由の文。当たった規則と組は、新しく出た誤りの辞書順の先頭 1 件を添える
KEPT_REASON = "既定の順序で足した after {ref} は、外すと計画の検査に新しく当たるので残した: {error}"


def _row(lanes: Lanes, name: str, key: str) -> Optional[LaneRow]:
    return next((r for r in rules._rows_of(lanes, name) if r.key == key), None)


def _overlap_listed(view: PlanView, lanes: Lanes, candidate: LiftCandidate) -> Optional[bool]:
    """組の 2 つの行の今の重なり。重なりが無ければ偽、すべてマージで解ければ真、解けない重なりがあるか、
    比べられない（行が無い・設計の値を待つ）なら None。比較から外した行（`view.released`）は重なりが無いとする。
    """
    other, key = rules._target(candidate.ref)
    mine, theirs = _row(lanes, candidate.lane, candidate.row), None if key is None else _row(lanes, other, key)
    if mine is None or theirs is None:
        return None
    sides = ((candidate.lane, mine), (other, theirs))
    if any(rules.touches_unsettled(view, name, row) for name, row in sides):
        return None
    if any((name, row.key) in view.released for name, row in sides):
        return False
    pairs = rules._touch_pairs(*(rules.row_scope(view, name, row) for name, row in sides))
    # 一覧は計画のリポジトリのものなので、2 本のレーンがどちらも計画のリポジトリのときだけ当てる
    same_repo = all(view.lane_repo(name) == view.repo for name, _ in sides)
    if not all(rules.merge_solvable(view.merge_files, a, b, same_repo) for a, b in pairs):
        return None
    return bool(pairs)


def _refused(view: PlanView, candidate: LiftCandidate) -> bool:
    """前に断った組で、その後に判定の入力が変わっていないか。"""
    checked = view.checked
    return checked is not None and tuple(candidate) in checked.refused and checked.basis == view.input_seqs


def _found(view: PlanView, lanes: Lanes) -> list[tuple[LiftCandidate, bool]]:
    """候補と、その重なりがマージで解けるものとして残っているか。辞書順（レーン・行のキー・`ref`）。"""
    pairs = sorted(LiftCandidate(name, p.row, p.ref) for name, spec in view.lanes.items() for p in spec.default_after)
    judged = ((c, _overlap_listed(view, lanes, c)) for c in pairs if not rules.after_met(c.ref, lanes) and not _refused(view, c))
    return [(c, listed) for c, listed in judged if listed is not None]


def lift_candidates(view: PlanView, lanes: Lanes) -> list[LiftCandidate]:
    """外す候補。計画全体の検査は呼ばない（観測のたびに打つので、組の 2 つの行だけを比べる）。"""
    return [candidate for candidate, _ in _found(view, lanes)]


def _view_without(view: PlanView, candidate: LiftCandidate) -> PlanView:
    """候補の `ref` を `after` から除いた計画。前後の鎖は検査が作り直すので、別の参照が支える辺は残る。"""
    spec = view.lanes[candidate.lane]
    after = tuple(a for a in spec.after if a != candidate.ref)
    return dataclasses.replace(view, lanes={**view.lanes, candidate.lane: dataclasses.replace(spec, after=after)})


def lift_decide(view: PlanView, lanes: Lanes) -> LiftDecision:
    """候補を並びの順に外してみて、変更前に無かった誤りが出なければ外す。`plan_errors` は候補が N 組なら N + 1 回で、
    候補が無ければ呼ばない。
    """
    found = _found(view, lanes)
    if not found:
        return LiftDecision((), ())
    before = set(rules.plan_errors(view, lanes))
    lifted: list[Lifted] = []
    kept: list[Kept] = []
    current = view
    for candidate, listed in found:
        changed = _view_without(current, candidate)
        added = set(rules.plan_errors(changed, lanes)) - before
        if added:
            kept.append(Kept(candidate, KEPT_REASON.format(ref=candidate.ref, error=min(added))))
        else:
            current = changed
            lifted.append(Lifted(candidate, current.lanes[candidate.lane].after, listed))
    return LiftDecision(tuple(lifted), tuple(kept))
