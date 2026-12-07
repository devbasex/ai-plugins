"""既定の順序の書き込み: 触る場所の重なりの知らせに順序を付ける（#4304 の決定 10。耐久ステップ `run.order_overlap`）と、
足した順序を外す（#5298。耐久ステップ `run.lift_order`）。"""

from __future__ import annotations

import dataclasses
from typing import Any

from ndf.progress import lane, model
from ndf.progress import plan as table
from ndf.progress.lane import lift, rules
from ndf.progress.lane.types import LANE_CHANGED, LIFT_RULE, ORDER_CHECKED, ORDER_KEPT, ORDER_RULE

# 知らせを閉じる理由（結果の語ごと）
ORDER_REASONS = {
    rules.ORDERED: "既定の順序で、レーン {lane} を {after} の後にした",
    rules.BASE_SYNC: "after は足さない（変えたファイルだけの重なり・マージ済みの作業・順序を付け直せるレーンが無い、のどれか）。後にマージする側がベースブランチをマージして直す",
    rules.LISTED: "after は足さない（各レーンが触る場所として設定または記録した範囲どうしの重なりが、すべてマージで解くファイルの一覧にある。変えたファイルだけの重なりは一覧と照らさず、順序の根拠にもしない）。後にマージする側がベースブランチをマージして直す",
}
# 外した理由（外してよい根拠 → 添える文）
LIFT_REASON = "重なりの元が無くなったので、既定の順序で足した after {ref} を外した（{why}）"
LIFT_WHY = {
    lift.LISTED: "重なりがすべてマージで解くファイルの一覧に当たる",
    lift.GONE: "触る場所の範囲が変わり、重なりが消えた",
    lift.RELEASED: "どちらかの行の作業がマージ済みで、重なりの比較から外れた",
}


def _adds_errors(view: lane.PlanView, rows: lane.Lanes, later: str, after: list[str]) -> bool:
    """レーン `later` の `after` を `after` にすると、計画の検査に新しく当たる箇所が出るか。"""
    spec = dataclasses.replace(view.lanes[later], after=tuple(after))
    changed = dataclasses.replace(view, lanes={**view.lanes, later: spec})
    return bool(set(lane.plan_errors(changed, rows)) - set(lane.plan_errors(view, rows)))


def _locked_running(conn: Any, plan_id: str) -> tuple[lane.PlanView, lane.Lanes] | None:
    """計画をロックして同じトランザクションで読み直す。動いていない計画なら None。"""
    lane.lock_plan(conn, plan_id)
    view, rows = lane.read_view(conn, plan_id)
    if view.state != lane.RUNNING:
        return None
    return view, rows


def write_order(conn: Any, plan_id: str, request: str) -> dict[str, Any] | None:
    """重なりの知らせに既定の順序（`rules.default_order`）を付ける。`after` を足して（`lane_changed`。中身に `rule` と、
    自動で外すときに追う組の `ref`・`row`）閉じるか、理由を書いて閉じる。足す `ref` が書く直前の `after` に既にあれば、
    `lane_changed` を書かずに閉じる（先に書いたオーガナイザーの `after` を、自動で外す組にしない。#5298 の受け入れ条件 7）。
    輪になる・計画の検査に新しく当たる組は書かずに `{"left": True}`。一覧のファイルだけの重なり（`listed`）は `after` を足さずに閉じる。
    閉じるイベントに結果の語を載せる（`Request.closed_rule`。#5298）。

    同じトランザクションで計画を読み直し、動いていない計画か、知らせが既に閉じていれば書かずに None。"""
    read = _locked_running(conn, plan_id)
    if read is None:
        return None
    view, rows = read
    found = view.requests.get(request)
    if found is None or found.closed is not None:
        return None
    word, later, ref = rules.default_order(view, rows, found.body)
    if word == rules.CYCLE:
        return {"left": True}
    out: dict[str, Any] = {"closed": True, "rule": word}
    if later is not None and ref is not None:
        if ref not in view.lanes[later].after:
            after = list(dict.fromkeys([*view.lanes[later].after, ref]))
            if _adds_errors(view, rows, later, after):
                return {"left": True}
            # 後にした側の行は、知らせのレーンと行の並びの同じ位置にある（2 つのレーンは別なので名前は重ならない）
            row = found.body["rows"][found.body["lanes"].index(later)]
            added = {"after": after, "rule": ORDER_RULE, "ref": ref, "row": row}
            table._append(conn, plan_id, [model.EventDraft(LANE_CHANGED, model.WORKFLOW_ACTOR, later, payload=added)])
        out = {**out, "lane": later, "after": ref}
    reason = ORDER_REASONS[word].format(lane=later, after=ref)
    # 閉じるイベントに結果の語 `rule` を載せる。知らせが開いていることは、ロックの下の読み直しで確かめた
    table._append(conn, plan_id, table._close_request(request, reason, model.WORKFLOW_ACTOR, {"rule": word}))
    return out


def write_lift(conn: Any, plan_id: str) -> dict[str, Any] | None:
    """既定の順序が足した `after` のうち、元の重なりが無くなったかマージで解けるものを外す（`lift.lift_decide`。#5298）。

    同じトランザクションで計画を読み直して決めるので、観測の後にオーガナイザーが書いた `after` は外さない。外した組は
    `lane_changed`、外すと計画の検査に新しく当たる組は `default_order_kept`（理由が変わったときだけ）に書き、断った組が
    あれば判定の入力の番号とともに `default_order_checked` を追記する。動いていない計画には書かずに None。"""
    read = _locked_running(conn, plan_id)
    if read is None:
        return None
    view, rows = read
    got = lift.lift_decide(view, rows)
    drafts = [
        model.EventDraft(
            LANE_CHANGED,
            model.WORKFLOW_ACTOR,
            item.candidate.lane,
            reason=LIFT_REASON.format(ref=item.candidate.ref, why=LIFT_WHY[item.why]),
            payload={"after": list(item.after), "rule": LIFT_RULE, "ref": item.candidate.ref},
        )
        for item in got.lifted
    ]
    basis = view.input_seqs
    if drafts:
        # 外した事象（`lane_changed`）は計画の判定の入力なので、計画の番号をその最後の番号へ進める。読み直さない
        basis = {**basis, view.machine_id: table._append(conn, plan_id, drafts)[-1]}
    if got.kept:
        # 外した事象で番号が進んだ後の値を残し、同じ組を次の観測で判定し直さない
        table._append(conn, plan_id, _kept_drafts(view, got.kept, basis))
    return {"lifted": len(got.lifted), "kept": len(got.kept)}


def _kept_drafts(view: lane.PlanView, kept: tuple[lift.Kept, ...], basis: dict[str, int]) -> list[model.EventDraft]:
    """外さなかった記録: 理由が組の最後の理由と違う組ごとの `default_order_kept` と、`default_order_checked` 1 件。"""
    last = {(name, p.row, p.ref): p.kept for name, spec in view.lanes.items() for p in spec.default_after}
    drafts = [
        model.EventDraft(ORDER_KEPT, model.WORKFLOW_ACTOR, c.lane, reason=reason, payload={"ref": c.ref})
        for c, reason in kept
        if last[tuple(c)] != reason
    ]
    checked = {"basis": dict(basis), "refused": [list(c) for c, _ in kept]}
    return [*drafts, model.EventDraft(ORDER_CHECKED, model.WORKFLOW_ACTOR, payload=checked)]
