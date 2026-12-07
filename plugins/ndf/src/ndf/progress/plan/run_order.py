"""触る場所の重なりの知らせに既定の順序を付ける書き込み（#4304 の決定 10）。耐久ステップ `run.order_overlap` が呼ぶ。"""

from __future__ import annotations

import dataclasses
from typing import Any

from ndf.progress import lane, model
from ndf.progress import plan as table
from ndf.progress.lane import rules
from ndf.progress.lane.types import ORDER_RULE

# 知らせを閉じる理由（結果の語ごと）
ORDER_REASONS = {
    rules.ORDERED: "既定の順序で、レーン {lane} を {after} の後にした",
    rules.BASE_SYNC: "after は足さない（変えたファイルだけの重なり・マージ済みの作業・順序を付け直せるレーンが無い、のどれか）。後にマージする側がベースブランチをマージして直す",
    rules.LISTED: "after は足さない（各レーンが触る場所として設定または記録した範囲どうしの重なりが、すべてマージで解くファイルの一覧にある。変えたファイルだけの重なりは一覧と照らさず、順序の根拠にもしない）。後にマージする側がベースブランチをマージして直す",
}


def _adds_errors(view: lane.PlanView, rows: lane.Lanes, later: str, after: list[str]) -> bool:
    """レーン `later` の `after` を `after` にすると、計画の検査に新しく当たる箇所が出るか。"""
    spec = dataclasses.replace(view.lanes[later], after=tuple(after))
    changed = dataclasses.replace(view, lanes={**view.lanes, later: spec})
    return bool(set(lane.plan_errors(changed, rows)) - set(lane.plan_errors(view, rows)))


def write_order(conn: Any, plan_id: str, request: str) -> dict[str, Any] | None:
    """重なりの知らせに既定の順序（`rules.default_order`）を付ける。`after` を足して（`lane_changed`。中身に `rule` と、
    自動で外すときに追う組の `ref`・`row`）閉じるか、理由を書いて閉じる。足す `ref` が書く直前の `after` に既にあれば、
    `lane_changed` を書かずに閉じる（先に書いたオーガナイザーの `after` を、自動で外す組にしない。#5298 の受け入れ条件 7）。
    輪になる・計画の検査に新しく当たる組は書かずに `{"left": True}`。一覧のファイルだけの重なり（`listed`）は `after` を足さずに閉じる。
    閉じるイベントに結果の語を載せる（`Request.closed_rule`。#5298）。

    同じトランザクションで計画を読み直し、動いていない計画か、知らせが既に閉じていれば書かずに None。"""
    lane.lock_plan(conn, plan_id)
    view, rows = lane.read_view(conn, plan_id)
    found = view.requests.get(request)
    if view.state != lane.RUNNING or found is None or found.closed is not None:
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
            table._append(conn, plan_id, [model.EventDraft("lane_changed", model.WORKFLOW_ACTOR, later, payload=added)])
        out = {**out, "lane": later, "after": ref}
    reason = ORDER_REASONS[word].format(lane=later, after=ref)
    # 閉じるイベントに結果の語 `rule` を載せる。知らせが開いていることは、ロックの下の読み直しで確かめた
    table._append(conn, plan_id, table._close_request(request, reason, model.WORKFLOW_ACTOR, {"rule": word}))
    return out
