"""計画の進行管理の事象（#4304）: 定義の書き込み元で書き、`ndf lanes status` の結果へ畳み込む。"""

from __future__ import annotations

from datetime import UTC, datetime

from ndf.checks import spec_model
from ndf.progress import lane, model, plan, store
from plan_decls import REPO, doc
from plan_decls import decl as _decl


def _sprint_of_a(conn):
    """レーン a と b の計画を作り、a の r1 を実行中にする。（計画の ID, スプリントの ID）。"""
    pid = plan.create_plan(conn, REPO, doc(_decl("a", [[1]]), _decl("b", [[3]], touches=("src/b",))), True)
    view, _ = lane.read_plan(conn, pid)
    sid = store.create_machine(conn, ("sprint", REPO, "a-r1"), view.lanes["a"].machine_id, None, [])
    lane.start_row(conn, pid, "a", "r1", sid)
    return pid, sid


def _write(conn, pid, drafts):
    store.append_events(conn, pid, drafts, store.read_events(conn, pid)[-1].seq)


def test_the_progress_events_are_written_by_their_actors_and_shown_in_the_status(opened):
    """開いたリクエストの回答と渡し方、レーンが自分で決めた記録を status が載せる。"""
    decided = {"row": "r1", "questions": [{"question": "名前をどうするか"}], "choice": "A", "reason": "推奨"}
    with store.transaction(opened) as conn:
        pid, sid = _sprint_of_a(conn)
        answer = {"result": "approved", "reason": "進める", "by": "human", "row": "r1", "sprint_id": sid}
        touched = {"row": "r1", "sprint_id": sid}
        ra = plan.open_request(conn, pid, {"lane": "a"}, "質問", "workflow")
        rb = plan.open_request(conn, pid, {"lane": "b", "kind": "run_down"}, "起動できない", "keeper")
        _write(
            conn,
            pid,
            [
                model.EventDraft("request_answered", "organizer", ra, payload=answer),
                model.EventDraft("answer_delivered", "workflow", ra, payload={"via": "launch"}),
                model.EventDraft("release_recorded", "workflow", rb, payload={"result": "rejected", "batch": [rb]}),
                model.EventDraft("release_dispatched", "workflow", rb, payload={"pr": 900, "head": "abc", "at": "t"}),
                model.EventDraft("release_assembly_started", "workflow", "1", payload={"generation": 1, "batch": [rb], "level": ""}),
                model.EventDraft("touches_released", "workflow", "a", payload=touched),
                model.EventDraft("touches_restored", "workflow", "a", payload=touched),
                model.EventDraft("lane_decided", "conductor", "a", payload=decided),
                model.EventDraft("lane_changed", "workflow", "b", reason="重なり", payload={"after": ["a/r1"], "rule": "default_order"}),
            ],
        )
        lane.checked_write(conn, pid, "a", [model.EventDraft("row_answered", "workflow", "r1", payload={"answer": {}})])
        view, _ = lane.read_plan(conn, pid)
        out = plan.status(conn, pid, datetime.now(UTC))
    assert out["metrics"]["decided"] == [{"lane": "a", **decided}]
    assert out["metrics"]["open_requests"] == [
        {"request": ra, "lane": "a", "reason": "質問", "answer": answer, "delivered": "launch"},
        {"request": rb, "lane": "b", "reason": "起動できない"},
    ]
    assert out["metrics"]["releases"] == {"released": 0, "rejected": 1}
    assert view.lanes["b"].after == ("a/r1",)
    assert list(spec_model.result_validator("lanes").iter_errors(out)) == []
