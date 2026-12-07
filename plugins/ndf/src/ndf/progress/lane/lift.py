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


# 外してよい根拠（`Lifted.why`）。重なりが残りすべてマージで解ける・触る場所の範囲が変わって重ならない・
# どちらかの行がマージ済みで比較から外れた
LISTED, GONE, RELEASED = "listed", "gone", "released"


class Lifted(NamedTuple):
    """外すと決めた組。`after` は外した後のレーンの `after`。`why` は外してよい根拠（`LISTED`・`GONE`・`RELEASED`）。"""

    candidate: LiftCandidate
    after: tuple[str, ...]
    why: str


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


def _lift_basis(view: PlanView, lanes: Lanes, candidate: LiftCandidate) -> Optional[str]:
    """組の 2 つの行を今比べて、外してよい根拠。比較から外した行（`view.released`）を含めば `RELEASED`、重なりが無ければ
    `GONE`、すべてマージで解ければ `LISTED`。比較から外した行を含む組は、設計の記録を待たずに `RELEASED`。
    解けない重なりがあるか、比べられないなら None。比べられないのは、行が無いか、
    設計の値を待つ（`touches_unsettled`）か、比べる設計の記録が今の設計 PR と違う PR の記録（`recorded_design_stale`。
    実装に入った後で設計を開き直した行を含む）とき。
    """
    other, key = rules._target(candidate.ref)
    mine, theirs = _row(lanes, candidate.lane, candidate.row), None if key is None else _row(lanes, other, key)
    if mine is None or theirs is None:
        return None
    sides = ((candidate.lane, mine), (other, theirs))
    # 比較から外れた行を含む組は、触る場所を比べずに外せるので、設計の記録を待たない（外せるかは計画の検査が決める）
    if any((name, row.key) in view.released for name, row in sides):
        return RELEASED
    if any(rules.touches_unsettled(view, name, row) or rules.recorded_design_stale(view, name, row) for name, row in sides):
        return None
    pairs = rules._touch_pairs(*(rules.row_scope(view, name, row) for name, row in sides))
    # 一覧は計画のリポジトリのものなので、2 本のレーンがどちらも計画のリポジトリのときだけ当てる
    same_repo = all(view.lane_repo(name) == view.repo for name, _ in sides)
    if not all(rules.merge_solvable(view.merge_files, a, b, same_repo) for a, b in pairs):
        return None
    return LISTED if pairs else GONE


def _refused(view: PlanView) -> frozenset[tuple[str, str, str]]:
    """前に断った組のうち、その後に判定の入力が変わっていないもの。入力が変わっていれば空。"""
    checked = view.checked
    return frozenset(checked.refused) if checked is not None and checked.basis == view.input_seqs else frozenset()


def _found(view: PlanView, lanes: Lanes) -> list[tuple[LiftCandidate, str]]:
    """候補と、外してよい根拠。辞書順（レーン・行のキー・`ref`）。"""
    refused = _refused(view)
    pairs = sorted(LiftCandidate(name, p.row, p.ref) for name, spec in view.lanes.items() for p in spec.default_after)
    judged = ((c, _lift_basis(view, lanes, c)) for c in pairs if c not in refused and not rules.after_met(c.ref, lanes))
    return [(c, why) for c, why in judged if why is not None]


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
    for candidate, why in found:
        changed = _view_without(current, candidate)
        added = set(rules.plan_errors(changed, lanes)) - before
        if added:
            kept.append(Kept(candidate, KEPT_REASON.format(ref=candidate.ref, error=min(added))))
        else:
            current = changed
            lifted.append(Lifted(candidate, current.lanes[candidate.lane].after, why))
    return LiftDecision(tuple(lifted), tuple(kept))
