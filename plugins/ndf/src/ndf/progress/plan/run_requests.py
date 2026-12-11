"""計画を進める耐久ワークフローが、計画のステートマシンへ書く・閉じる知らせのリクエスト（`ndf.progress.plan.run` から分けた）。

知らせの種類（リクエストの中身の kind）・中身の項目・理由と、書く関数（`write_report`・`withdraw_report`・`write_close_disk`）を持つ。
耐久ステップは `run` にあり、名前は `run` からも読める。
"""

from __future__ import annotations

from typing import Any

from ndf.progress import lane, model
from ndf.progress import plan as table
from ndf.progress.lane import machine
from ndf.progress.plan import deliver as delivery
from ndf.progress.plan import run_decide
from ndf.progress.plan.run_decide import Report

# 起動できなかったレーン・止まったレーンの知らせ（計画のステートマシンのリクエストの中身の kind）と、リクエストを書く主体
LAUNCH_FAILED, LANE_STALLED, HALT_FAILED = run_decide.LAUNCH_FAILED, run_decide.LANE_STALLED, run_decide.HALT_FAILED
DELIVERY_FAILED = run_decide.DELIVERY_FAILED
RELIST_PENDING = run_decide.RELIST_PENDING
DISK_LOW = run_decide.DISK_LOW
# リクエストの中身で、知らせのキーを持つ項目（知らせの kind → 項目）と、リクエストの理由。返送できない知らせのキーは
# 返送の対象のリクエストのキーで、返送の対象の選び方（`deliver.pending`）が同じ項目を読む
NOTICE_FIELDS = {
    LAUNCH_FAILED: "launch",
    LANE_STALLED: "stall",
    HALT_FAILED: "halt",
    DELIVERY_FAILED: delivery.DELIVERY_FIELD,
    RELIST_PENDING: "relist",
    DISK_LOW: machine.DISK,
}
NOTICE_REASONS = {
    LAUNCH_FAILED: "レーン {} を起動できない",
    LANE_STALLED: "レーン {} が止まった",
    HALT_FAILED: "終わったレーン {} のラッパーを止められない",
    DELIVERY_FAILED: "レーン {} へ回答を返送できない",
    RELIST_PENDING: "最後の行の後の一覧の作り直しが済んでいない",
    DISK_LOW: "ディスクの空きが下限を下回り、レーンの起動を待たせている",
}
REPORT_ACTOR = model.WORKFLOW_ACTOR


def write_report(conn: Any, plan_id: str, notice: Report) -> str | None:
    """起動できなかったレーン・止まったレーン・止められないラッパー（`notice.kind`）を計画のステートマシンのリクエストとして書き、
    開いたリクエストのキーを返す。`notice.facts` はリクエストの中身へ足す。

    判断が使った写しは起動の前のもので、その間に計画が止められていることがある。同じトランザクションで計画の状態を
    読み直し、動いていない・区切りで止めた計画でなければ（終わった計画のステートマシンへは事象を書けない）書かずに None を返す。
    """
    view, _ = lane.read_plan(conn, plan_id)
    if view.state not in run_decide.WATCHED_STATES:
        return None
    if notice.kind == DISK_LOW:
        # 書いた後、耐久ステップの結果を残す前に落ちると、回復が同じ知らせを打ち直す。`disk_low` は計画に 1 件なので、
        # 開いているものがあればそのキーを返し、2 件目を書かない
        opened = next((r.key for r in view.open_requests() if r.body.get("kind") == DISK_LOW), None)
        if opened is not None:
            return opened
    facts = {str(k): v for k, v in notice.facts}
    body = {**facts, "lane": notice.lane, "kind": notice.kind, NOTICE_FIELDS[notice.kind]: notice.key, "detail": notice.detail}
    return table.open_request(conn, plan_id, body, NOTICE_REASONS[notice.kind].format(notice.lane), REPORT_ACTOR)


def withdraw_report(conn: Any, plan_id: str, request: str, lane_name: str) -> bool | None:
    """止まりの知らせのリクエストを、レーンが動き出したので閉じる（#2585）。計画が動いていない・区切りで止めた計画でない・
    リクエストが既に閉じていれば書かずに None を返す。"""
    view, _ = lane.read_plan(conn, plan_id)
    if delivery.watched_open(view, request) is None:
        return None
    table.close_request(conn, plan_id, request, f"レーン {lane_name} が動き出した", REPORT_ACTOR)
    return True


def write_close_disk(conn: Any, plan_id: str) -> bool | None:
    """開いている `disk_low` のリクエストをすべて閉じる（空きが下限以上に戻った）。書いたら真。計画が動いていない・区切りで
    止めた計画でない・開いていなければ書かずに None を返す（終わった計画のステートマシンへは事象を書けない）。"""
    view, _ = lane.read_plan(conn, plan_id)
    keys = [r.key for r in view.open_requests() if r.body.get("kind") == DISK_LOW]
    if view.state not in run_decide.WATCHED_STATES or not keys:
        return None
    for key in keys:
        table.close_request(conn, plan_id, key, "ディスクの空きが下限以上に戻った", REPORT_ACTOR)
    return True
