"""相手役を起動せずに前回の結果を返すかの判定と、延長ラウンドが残らない停止の状態。`drive` から呼ぶ。

返す経路は 2 つある。収束か責了で終わった結果（`reviewed_result`。#3941）と、上限で止まった区分の結果（`exhausted`。#5108）である。
`drive.py` をファイルの上限（`rules.json` の `max_lines`）の内に収めるために分けた。`drive` を import せず、レビューの条件は
呼び手が渡す `basis_of`（HEAD の SHA から `scope_decide.Basis`）で受ける。状態ファイルへは書かない。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf.domains.crossreview import drive_tests, scope_decide, seats, store
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview import rounds_decide as rd
from ndf.domains.crossreview.settings import DriveStopped

BasisOf = Callable[[str], scope_decide.Basis]
# 上限で止まった区分の記録を比べられずに回し直すときの注意（#5108 の決定 3）
UNCOMPARABLE_STOP = "上限で止まった区分の記録を比べられないので回し直す: {reason}"
NO_SETTINGS_RECORD = "止まったラウンドの記録にラウンドテストの設定が無い"
# 上限で止まった区分の結果を返したときの過程の 1 行
RETURNED = "head・条件が変わらず新しい材料も無いので、区分 {pool} の止まった結果を返した"


class Exhausted(NamedTuple):
    """前回の結果を返す、上限で止まった区分。`detail` は止まりの文、`rows` はその区分の記録、`plan` は今の上限で当て直した計画。
    `head` は止まったときの head（今の HEAD と同じ。MVV の確かめ直しの対象）、`carried` は止まったラウンドでまだ決めていなかった
    足すべき内容のすべて（要約に保存し、`--findings` の有無と中身によらず結果の判定で扱う。重なりは判定が id と本文の組で除く）。"""

    detail: str
    pool: str
    rows: list[Mapping[str, Any]]
    plan: rd.RoundPlan
    head: str
    carried: tuple[fin.Handed, ...]


def reviewed_result(run: Any, basis_of: BasisOf) -> tuple[bool, bool]:
    """前回の結果をそのまま返せるか（最後のラウンドが収束か責了で、その head（責了は責了としたコミット）が今の HEAD、比較基点が
    今の `--base` と HEAD の merge-base の SHA と同じで、今回の相手役が全員そのラウンドを読んでいて、未解決の指摘も決めていない足すべき内容も無い）。
    比較基点が違えば PR の全差分が変わっている（PR 3944 の r2-1）。読んでいない相手役がいれば全差分から読ませる（r2-2）。
    そのラウンドと今の重点が違えば、足した重点でまだ読んでいないので回し直す（r4-3）。ユニットの指示の中身が違えば、今の範囲で
    まだ読んでいないので回し直す（#4369）。PR を巻き直した後（#3780）と、そのラウンドが読んだ PR が違うとき（#4369。識別子の記録が無い
    ラウンドは、読んだ PR の確認を求める起動だけが違うとみなす）は回し直す。MVV が違えば、今の MVV に反しないかをまだ
    確かめていないので回し直す（#4076）。2 つ目の値は `scope_decide.rereads_earlier_version`（計画の `reread`。PR 5577 の r8-4）。"""
    last = store.last_round(run.data)
    if last.get("verdict") not in fin.REVIEWED:
        return False, False
    head = run.g.rev_parse("HEAD")
    # 前回埋めた席を欠けた相手役の代わりにも数える（名指しが 1 者なら数えない。#3955）。テストの記録も同じ head・設定で必要（#4850）
    basis, digest = basis_of(head), drive_tests.test_settings(run)
    reusable = scope_decide.reusable_record(last, basis, head, digest)
    if not reusable and not scope_decide.rereads_earlier_version(last, basis, head, digest):
        return False, False
    open_, handed = run.journal.pending(run.cfg.handed)
    settled = not open_ and not handed
    return settled and reusable, settled and not reusable


def exhausted(run: Any, pool: str, pending: Optional[Mapping[str, Any]], basis_of: BasisOf) -> Optional[Exhausted]:
    """上限で止まった区分の結果を返せるなら、その区分（#5108 の決定 1）。`pool` は今の起動の区分、`pending` は判定待ちのラウンドの
    記録。安い条件から順に確かめ、Git でラウンドテストの設定を読む比較を最後にする。記録に比べる値が欠けているか、設定を
    読めなければ、注意に載せて None（回し直す。決定 3）。"""
    try:
        rows = rd.stopped_rows(store.list_of(run.data, store.ROUNDS), pending, pool)
        if rows is None:
            return None
        last, stopped = rows[-1], str(rows[-1][rd.POOL])
        recorded = run.data.get(rd.GATE_REJECTIONS)
        recorded = recorded if type(recorded) is int else 0
        plan = rd.spent_plan(rows, rd.Counts(run.cfg.max_rounds, run.cfg.extension_rounds, run.cfg.gate_rejections, recorded), stopped)
        if plan is None:
            return None
        # 変更要求の増加と新しい足すべき内容は HEAD によらず回し直すので、HEAD を読む前に比べる（Git を起動しない）
        if run.cfg.gate_rejections > recorded or not rd.handed_known(last, run.journal.pending(run.cfg.handed)[1]):
            return None
        head = run.g.rev_parse("HEAD")
        if rd.stopped_head(last) != head:
            return None
        same = scope_decide.same_conditions(last, basis_of(head), drive_tests.test_settings(run))
        if same is None:
            raise rd.Unjudgeable(NO_SETTINGS_RECORD)
    except (rd.Unjudgeable, DriveStopped) as exc:
        # 設定が実際に必要になるラウンドテストの前で、同じ確かめがもう一度止める
        run.warnings.append(UNCOMPARABLE_STOP.format(reason=exc))
        return None
    if not same:
        return None
    detail = rd.exhausted_detail(plan, stopped, run.cfg.settings.limits_ignored)
    return Exhausted(detail, stopped, rows, plan, head, rd.handed_given(last))


def restore_stop(run: Any, spent: Exhausted) -> Exhausted:
    """上限で止まった区分の結果を返すことを注意と過程に残し、`spent` をそのまま返す。延長ラウンドが残らない停止だった区分は、元の
    停止と同じ状態を入れ直し、結果の判定と欠けをそろえる（#5108）。"""
    run.warnings.append(spent.detail)
    run.process.append({"run": f"round {spent.rows[-1].get('round')}", "result": RETURNED.format(pool=spent.pool)})
    seats.reused_warnings(run)
    if rd.reserve_short(spent.plan, spent.rows):
        reserve_stop(run, spent.plan, spent.pool, spent.rows)
    return spent


def _unread_fix(last: Mapping[str, Any]) -> bool:
    """区分の最後のラウンドに、相手役がまだ読んでいない修正が残るか。責了（`signed_off`）で終えたラウンドの修正は、直した側の責任で
    レビュー済みと同じに扱うので数えない。"""
    return last.get("verdict") != fin.SIGNED_OFF and rd.unreviewed_fix(last)


def reserve_stop(run: Any, plan: rd.RoundPlan, pool: str, rows: Sequence[Mapping[str, Any]]) -> str:
    """延長ラウンドが残らない停止の状態（`incomplete` の停止と、続けるのに必要な値・最後の修正が読まれたか）を `run` に入れ、止まりの
    文を返す。読まれていない修正は重要度を問わずに判定する（major の修正を送った後に誤りで止まった区分も載せる。#5120）。"""
    detail = rd.no_reserve_detail(plan, pool, run.cfg.settings.limits_ignored)
    run.stop = ("incomplete", detail)
    run.extension = fin.extension_record(rd.required_extension(plan), bool(rows) and _unread_fix(rows[-1]))
    return detail
