"""一覧を使う計画の完了と、一覧から割り当てたレーンの書き手（#4050 の Task 12）。"""

from __future__ import annotations

from ndf.progress import lane, plan, store
from ndf.progress.plan import idle
from plan_decls import REPO, doc
from plan_decls import decl as _decl
from idle_lists import list_idle
from plan_rows import run_sprint as _run_sprint


def _doc(*lanes, **extra):
    return doc(*lanes, rules=["develop へ出す"], **extra)


def _view(st, pid):
    with store.transaction(st) as conn:
        return lane.read_view(conn, pid)


def _list_idle(st, pid, issues, ended_seq=0):
    with store.transaction(st) as conn:
        return list_idle(conn, pid, issues, ended_seq)


def _ended_seq(st, pid):
    return _view(st, pid)[0].idle.ended_seq


def test_plan_does_not_complete_while_the_list_has_an_issue_or_waits_for_its_relist(opened):
    """一覧に飛ばさない課題が残る間と、最後の行の後の作り直しが済まない間は完了にしない（#4050 の Task 12・I7）。"""
    with store.transaction(opened) as conn:
        pid = plan.create_plan(conn, REPO, _doc(_decl("a", [[1]])), True)
    seq = _list_idle(opened, pid, [5])
    _run_sprint(opened, pid, "a", "r1", "s1")
    with store.transaction(opened) as conn:
        # 一覧に 5 が残り、作り直しも済んでいない
        assert plan.complete_plan(conn, pid) is False
    # 断られた 5 を飛ばしても、作り直しが済むまで閉じない
    with store.transaction(opened) as conn:
        assert plan.complete_plan(conn, pid, [(5, seq)]) is False
    listed = _list_idle(opened, pid, [5], ended_seq=_ended_seq(opened, pid))
    with store.transaction(opened) as conn:
        # 作り直しの後の 5 は世代が進んだので、前の失敗では飛ばさない
        assert plan.complete_plan(conn, pid, [(5, seq)]) is False
        assert plan.complete_plan(conn, pid, [(5, listed)]) is True
    assert _view(opened, pid)[0].state == "completed"


def test_plan_without_a_list_completes_as_before_and_an_empty_relist_closes_it(opened):
    with store.transaction(opened) as conn:
        pid = plan.create_plan(conn, REPO, _doc(_decl("a", [[1]])), True)
    _run_sprint(opened, pid, "a", "r1", "s1")
    _list_idle(opened, pid, [], ended_seq=0)
    with store.transaction(opened) as conn:
        assert plan.complete_plan(conn, pid) is False
    _list_idle(opened, pid, [], ended_seq=_ended_seq(opened, pid))
    with store.transaction(opened) as conn:
        assert plan.complete_plan(conn, pid) is True


def test_a_pin_after_the_refusal_keeps_the_plan_open(opened):
    """断られた X に後から pin を書くと、X の世代が進んだので完了の確かめで外れる（課題の番号だけで飛ばすと閉じて落ちる）。"""
    with store.transaction(opened) as conn:
        pid = plan.create_plan(conn, REPO, _doc(_decl("a", [[1]])), True)
    _run_sprint(opened, pid, "a", "r1", "s1")
    seq = _list_idle(opened, pid, [5], ended_seq=_ended_seq(opened, pid))
    with store.transaction(opened) as conn:
        idle.adjust(conn, pid, 5, "pin", "急ぐ", "organizer")
        assert plan.complete_plan(conn, pid, [(5, seq)]) is False


def test_a_relist_notice_closed_without_relisting_lets_the_plan_complete(opened):
    with store.transaction(opened) as conn:
        pid = plan.create_plan(conn, REPO, _doc(_decl("a", [[1]])), True)
    _list_idle(opened, pid, [])
    _run_sprint(opened, pid, "a", "r1", "s1")
    ended = _ended_seq(opened, pid)
    with store.transaction(opened) as conn:
        body = {"lane": "", "kind": "relist_pending", "relist": f"relist:{ended}", "detail": "x"}
        key = plan.open_request(conn, pid, body, "作り直しが済んでいない", "workflow")
        assert plan.complete_plan(conn, pid) is False
        plan.close_request(conn, pid, key, "作り直さない")
        assert plan.complete_plan(conn, pid) is True


def test_a_lane_added_by_the_workflow_records_its_writer_and_issue(opened):
    with store.transaction(opened) as conn:
        pid = plan.create_plan(conn, REPO, _doc(_decl("a", [[1]])), True)
        plan.assign_lane(conn, pid, _decl("i5", [[5]], touches=()), 5)
        last = store.read_events(conn, pid)[-1].draft
    assert last.kind == "lane_added" and last.actor == "workflow" and last.payload["idle"] == 5
