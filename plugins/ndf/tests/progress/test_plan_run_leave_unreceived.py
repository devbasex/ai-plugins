"""待機を出る手の結果が受領されなかった試行の番号（`unreceived`）を更新する振る舞いを固定する（#5151）。

`_after_leave` は (1) 前の試行が受領されずに終わった（`unreceived`）とき、(4) 打って失敗し試行の番号（`tried`）が返ったときに、
同じキーの組を外して新しい番号を末尾へ足す。判断（`run_decide`）は DB を使わずに確かめる。
"""

from __future__ import annotations

from dataclasses import replace

from ndf.progress.plan import run_decide
from ndf.progress.plan.run_decide import Done, Observe, Policy, RunState

POLICY = Policy(poll=30.0, attempts=5)


def _item():
    return {
        "lane": "b",
        "row": "r1",
        "sid": "sb",
        "seq": 7,
        "covers": [["approval", "q1"]],
        "requests": ["q1"],
        "reserved": None,
        "spent": [],
        "vanished": False,
        "route": "launch",
    }


def _snap():
    snap = run_decide.snapshot("running", False, [], [["a", "r1", "sa"]])
    snap = run_decide.with_halts(run_decide.with_stalls(snap, []), [])
    snap = run_decide.with_idle(snap, [], 1, 4)
    return run_decide.with_standby(snap, [_item()], [])


def _leave_with(unreceived):
    """写しを読んで待機を出る手を作り、そのときの `unreceived` を与えた状態を返す。"""
    nxt = run_decide.decide(POLICY, RunState(), Done(Observe(), _snap()))
    assert isinstance(nxt.act, run_decide.Leave)
    return nxt.act, replace(nxt.state, unreceived=unreceived)


def _after(unreceived, value):
    act, state = _leave_with(unreceived)
    return act.key, run_decide.decide(POLICY, state, Done(act, value)).state


def test_a_new_unreceived_number_is_appended_after_the_other_keys_and_counted_once():
    key = run_decide._next_key("sb", 7)
    _, after = _after((("x", 1), ("y", 2)), {"ok": True, "sent": True, "unreceived": 4, "detail": "未受領"})
    assert after.unreceived == (("x", 1), ("y", 2), (key, 4))
    assert after.count(key) == 1


def test_an_unreceived_number_already_counted_leaves_the_order_and_count_unchanged():
    key = run_decide._next_key("sb", 7)
    before = (("x", 1), (key, 4), ("y", 2))
    _, after = _after(before, {"ok": True, "sent": True, "unreceived": 4, "detail": "未受領"})
    assert after.unreceived == before
    assert after.count(key) == 0


def test_a_different_unreceived_number_drops_the_old_pair_and_appends_the_new_one_at_the_end():
    key = run_decide._next_key("sb", 7)
    _, after = _after((("x", 1), (key, 3), ("y", 2)), {"ok": True, "sent": True, "unreceived": 4, "detail": "未受領"})
    assert after.unreceived == (("x", 1), ("y", 2), (key, 4))
    assert after.count(key) == 1


def test_a_failed_send_with_a_tried_number_drops_the_old_pair_and_appends_it_at_the_end():
    key = run_decide._next_key("sb", 7)
    _, after = _after((("x", 1), (key, 3), ("y", 2)), {"ok": False, "sent": True, "tried": 6, "detail": "失敗"})
    assert after.unreceived == (("x", 1), ("y", 2), (key, 6))
    assert after.count(key) == 1


def test_a_failed_send_with_a_tried_number_is_appended_for_a_key_not_yet_recorded():
    key = run_decide._next_key("sb", 7)
    _, after = _after((("x", 1),), {"ok": False, "sent": True, "tried": 6, "detail": "失敗"})
    assert after.unreceived == (("x", 1), (key, 6))


def test_a_failed_send_without_a_tried_number_keeps_unreceived():
    key = run_decide._next_key("sb", 7)
    before = (("x", 1), (key, 3))
    _, after = _after(before, {"ok": False, "sent": True, "detail": "失敗"})
    assert after.unreceived == before
    assert after.count(key) == 1


def test_unreceived_and_tried_in_one_result_leave_a_single_pair_with_the_tried_number_and_count_twice():
    key = run_decide._next_key("sb", 7)
    _, after = _after((("x", 1), (key, 3), ("y", 2)), {"ok": False, "sent": True, "unreceived": 4, "tried": 6, "detail": "失敗"})
    assert after.unreceived == (("x", 1), ("y", 2), (key, 6))
    assert after.count(key) == 2


def test_a_successful_send_without_unreceived_keeps_unreceived():
    key = run_decide._next_key("sb", 7)
    before = (("x", 1), (key, 3))
    _, after = _after(before, {"ok": True, "sent": True, "tried": 6, "detail": "起動した"})
    assert after.unreceived == before
    assert key in after.launched
