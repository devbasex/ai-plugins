"""`_tick_deliveries`（読み直しの直後に返送の回数と猶予を数え直す）の今の振る舞いを固定する（I-006 のリファクタリングの前）。"""

from __future__ import annotations

from dataclasses import replace

from ndf.progress.plan import deliver_decide, run_decide
from ndf.progress.plan.run_decide import DELIVERY_FAILED, Policy, Report, RunState

P = Policy(poll=30.0, attempts=2, deliver_attempts=2, deliver_grace=60.0)


def _state(*deliveries, delivered=(), unreported=()):
    snap = run_decide.snapshot("running", False, [], [("a", "r1", "s1")])
    snap = run_decide.with_halts(run_decide.with_stalls(snap, []), [])
    snap = run_decide.with_progress(snap, list(deliveries))
    return replace(RunState(), snapshot=run_decide.Snapshot.of(snap), delivered=tuple(delivered), unreported=tuple(unreported))


def test_closed_requests_are_dropped_from_the_counts():
    state = _state(("q1", "a", "r1", False, False, False), delivered=[("gone", 1, 1), ("q1", 1, 0)])
    out = deliver_decide._tick_deliveries(state, P)
    assert out.delivered == (("q1", 1, 0),)


def test_waits_advance_while_delivered_and_not_received():
    state = _state(("q1", "a", "r1", True, False, False), delivered=[("q1", 0, 0)])
    out = deliver_decide._tick_deliveries(state, P)
    assert out.delivered == (("q1", 0, 1),)
    assert out.errors == ()


def test_waits_do_not_advance_when_not_delivered_or_resumed_or_without_row():
    for d in [(False, False), (True, True)]:
        state = _state(("q1", "a", "r1", d[0], d[1], False), delivered=[("q1", 0, 0)])
        assert deliver_decide._tick_deliveries(state, P).delivered == (("q1", 0, 0),)
    state = _state(("q1", "a", "", True, False, False), delivered=[("q1", 0, 0)])
    assert deliver_decide._tick_deliveries(state, P).delivered == (("q1", 0, 0),)


def test_crossing_the_grace_counts_one_failure_once():
    state = _state(("q1", "a", "r1", True, False, False), delivered=[("q1", 0, 1)])
    out = deliver_decide._tick_deliveries(state, P)
    assert out.delivered == (("q1", 1, 2),)
    assert len(out.errors) == 1 and out.errors[0].startswith("q1: ")
    assert out.unreported == ()
    # 猶予を過ぎた後の観測では数えない
    again = deliver_decide._tick_deliveries(replace(state, delivered=(("q1", 0, 2),)), P)
    assert again.delivered == (("q1", 0, 3),)
    assert again.errors == ()


def test_reaching_the_limit_queues_delivery_failed():
    state = _state(("q1", "a", "r1", True, False, False), delivered=[("q1", 1, 1)])
    out = deliver_decide._tick_deliveries(state, P)
    assert out.delivered == (("q1", 2, 2),)
    assert [(u.lane, u.key, u.kind) for u in out.unreported] == [("a", "q1", DELIVERY_FAILED)]


def test_counts_reset_when_delivery_failed_was_closed():
    state = _state(("q1", "a", "r1", True, False, False), delivered=[("q1", 2, 5)])
    assert deliver_decide._tick_deliveries(state, P).delivered == (("q1", 0, 0),)


def test_counts_are_kept_while_delivery_failed_is_open_or_still_queued():
    state = _state(("q1", "a", "r1", True, False, True), delivered=[("q1", 2, 5)])
    assert deliver_decide._tick_deliveries(state, P).delivered == (("q1", 2, 5),)
    queued = Report("a", "q1", "x", DELIVERY_FAILED)
    state = _state(("q1", "a", "r1", True, False, False), delivered=[("q1", 2, 5)], unreported=[queued])
    out = deliver_decide._tick_deliveries(state, P)
    # 回数は 0 に戻さず、猶予を過ぎた後なので失敗は増やさず待ちだけ進む
    assert out.delivered == (("q1", 2, 6),)
    assert out.errors == ()
