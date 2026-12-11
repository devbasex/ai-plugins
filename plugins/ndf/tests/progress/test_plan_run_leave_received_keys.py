"""引き継いだ予約の受領の確かめ（`run_leave._received_keys`）の振る舞いを固定する（#5151）。

受領の根拠は (1) `waits.wait_received` が真、(2) 返送を試す手（`route` が `deliver`）で、承認の質問の回答が入力済み（`entered`）。
根拠のある待ちを覆いの順に返し、そのうち予約より後の渡した記録の無い承認のキーへ `answer_delivered`（経路 `reconcile`）を補う。
保存先とリレーの読み口は差し替え、DB を使わずに確かめる。
"""

from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from ndf.progress import lane
from ndf.progress.lane import waits
from ndf.progress.lane.types import APPROVAL_WAIT, PHASE_WAIT
from ndf.progress.plan import deliver as delivery
from ndf.progress.plan import leave_probe, run_leave
from ndf.progress.plan.run_decide import Leave

WRAPPER = "wrap-b"
SPEC = {"plan_id": "p1"}
MARK = SimpleNamespace(seq=10)
ROW = object()


def _request(key, tool_use_id="tu-x", delivered_seq=0):
    body = {"tool_use_id": tool_use_id} if tool_use_id is not None else {}
    return lane.Request(key=key, lane="b", body=body, reason=None, delivered_seq=delivered_seq)


def _act(covers, route="deliver"):
    requests = tuple(key for reason, key in covers if reason == APPROVAL_WAIT)
    return Leave(lane="b", row="r1", sprint="sb", seq=7, covers=tuple(covers), requests=requests, route=route)


@pytest.fixture
def env(monkeypatch):
    """受領の判定・入力済みの読み口・渡した記録の書き込みを差し替え、呼ばれた値を集める。"""
    got = SimpleNamespace(received=set(), entered=set(), entered_calls=[], recorded=[], opened=0)

    def wait_received(view, row, mark, wait):
        assert row is ROW and mark is MARK
        return (wait.reason, wait.key) in got.received

    def entered(wrapper, tool_use_id):
        got.entered_calls.append((wrapper, tool_use_id))
        return tool_use_id in got.entered

    probe = SimpleNamespace(entered=entered)

    @contextmanager
    def conn(spec):
        got.opened += 1
        yield "conn"

    def record(c, plan_id, key, via):
        got.recorded.append((c, plan_id, key, via))
        return True

    monkeypatch.setattr(waits, "wait_received", wait_received)
    monkeypatch.setattr(leave_probe, "installed", lambda: probe)
    monkeypatch.setattr(run_leave, "_conn", conn)
    monkeypatch.setattr(delivery, "record_delivered", record)
    return got


def _run(requests, act):
    view = SimpleNamespace(requests={r.key: r for r in requests})
    return run_leave._received_keys(SPEC, view, ROW, act, MARK, WRAPPER)


def _recorded(*keys):
    return [("conn", "p1", key, delivery.VIA_RECONCILE) for key in keys]


def test_received_approval_without_later_delivery_is_returned_and_recorded(env):
    env.received = {(APPROVAL_WAIT, "q1")}
    out = _run([_request("q1", delivered_seq=3)], _act([(APPROVAL_WAIT, "q1")]))
    assert out == [(APPROVAL_WAIT, "q1")]
    assert env.recorded == _recorded("q1")
    assert env.entered_calls == []


def test_received_approval_with_delivery_after_the_reservation_is_not_recorded_again(env):
    env.received = {(APPROVAL_WAIT, "q1")}
    for seq in (10, 11):
        out = _run([_request("q1", delivered_seq=seq)], _act([(APPROVAL_WAIT, "q1")]))
        assert out == [(APPROVAL_WAIT, "q1")]
    assert env.recorded == []
    assert env.opened == 0


def test_entered_answer_counts_as_received_on_the_deliver_route(env):
    env.entered = {"tu-1"}
    out = _run([_request("q1", tool_use_id="tu-1")], _act([(APPROVAL_WAIT, "q1")]))
    assert out == [(APPROVAL_WAIT, "q1")]
    assert env.entered_calls == [(WRAPPER, "tu-1")]
    assert env.recorded == _recorded("q1")


def test_entered_answer_is_compared_as_a_string(env):
    env.entered = {"42"}
    out = _run([_request("q1", tool_use_id=42)], _act([(APPROVAL_WAIT, "q1")]))
    assert out == [(APPROVAL_WAIT, "q1")]
    assert env.entered_calls == [(WRAPPER, "42")]


def test_entered_answer_with_later_delivery_is_returned_without_recording(env):
    env.entered = {"tu-1"}
    out = _run([_request("q1", tool_use_id="tu-1", delivered_seq=12)], _act([(APPROVAL_WAIT, "q1")]))
    assert out == [(APPROVAL_WAIT, "q1")]
    assert env.recorded == []


def test_entered_answer_is_not_received_on_the_launch_route(env):
    env.entered = {"tu-1"}
    out = _run([_request("q1", tool_use_id="tu-1")], _act([(APPROVAL_WAIT, "q1")], route="launch"))
    assert out == []
    assert env.entered_calls == []
    assert env.recorded == []
    assert env.opened == 0


def test_not_entered_answer_is_not_received(env):
    out = _run([_request("q1", tool_use_id="tu-1")], _act([(APPROVAL_WAIT, "q1")]))
    assert out == []
    assert env.entered_calls == [(WRAPPER, "tu-1")]
    assert env.recorded == []


@pytest.mark.parametrize("tool_use_id", [None, ""])
def test_request_without_tool_use_id_is_not_checked_for_entered(env, tool_use_id):
    env.entered = {""}
    out = _run([_request("q1", tool_use_id=tool_use_id)], _act([(APPROVAL_WAIT, "q1")]))
    assert out == []
    assert env.entered_calls == []


def test_approval_missing_from_the_view_is_returned_when_received_but_not_recorded(env):
    env.received = {(APPROVAL_WAIT, "q9")}
    out = _run([], _act([(APPROVAL_WAIT, "q9")]))
    assert out == [(APPROVAL_WAIT, "q9")]
    assert env.recorded == []


def test_approval_missing_from_the_view_is_not_received_by_entered(env):
    out = _run([], _act([(APPROVAL_WAIT, "q9")]))
    assert out == []
    assert env.entered_calls == []


def test_received_phase_wait_is_returned_without_recording_even_if_a_request_shares_the_key(env):
    env.received = {(PHASE_WAIT, "5")}
    out = _run([_request("5")], _act([(PHASE_WAIT, "5")]))
    assert out == [(PHASE_WAIT, "5")]
    assert env.recorded == []


def test_unreceived_phase_wait_is_not_checked_for_entered(env):
    env.entered = {"tu-x"}
    out = _run([_request("5")], _act([(PHASE_WAIT, "5")]))
    assert out == []
    assert env.entered_calls == []


def test_partial_receipt_keeps_cover_order_and_records_before_returning_in_one_connection(env):
    env.received = {(PHASE_WAIT, "5"), (APPROVAL_WAIT, "q3"), (APPROVAL_WAIT, "q4")}
    env.entered = {"tu-1"}
    requests = [
        _request("q1", tool_use_id="tu-1"),
        _request("q2", tool_use_id="tu-2"),
        _request("q3", tool_use_id="tu-3", delivered_seq=2),
        _request("q4", tool_use_id="tu-4", delivered_seq=20),
    ]
    covers = [(APPROVAL_WAIT, "q3"), (APPROVAL_WAIT, "q2"), (PHASE_WAIT, "5"), (APPROVAL_WAIT, "q1"), (APPROVAL_WAIT, "q4")]
    out = _run(requests, _act(covers))
    assert out == [(APPROVAL_WAIT, "q3"), (PHASE_WAIT, "5"), (APPROVAL_WAIT, "q1"), (APPROVAL_WAIT, "q4")]
    assert env.recorded == _recorded("q3", "q1")
    assert env.opened == 1
    # 受領の判定が真の待ちは入力済みを読まない
    assert env.entered_calls == [(WRAPPER, "tu-2"), (WRAPPER, "tu-1")]


def test_nothing_received_opens_no_connection(env):
    out = _run([_request("q1", tool_use_id="tu-1")], _act([(APPROVAL_WAIT, "q1"), (PHASE_WAIT, "5")]))
    assert out == []
    assert env.recorded == []
    assert env.opened == 0
