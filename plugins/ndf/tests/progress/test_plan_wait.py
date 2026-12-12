"""オーガナイザーの `ndf lanes wait`（#3097・SF9 の待ちの結果のルート、3346-5 の止まりの知らせ）。"""

from __future__ import annotations

import functools
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from plan_cli_calls import run_cli as _cli
from plan_cli_calls import write_plan_file as _plan_file

from ndf.contracts import limits
from ndf.progress import lane, plan, store, store_defer
from ndf.progress.plan import keep, wait, wait_decide
from ndf.progress.plan.wait_decide import Seen
from plan_decls import REPO, decl, doc


def _doc():
    return doc(decl("a", [[1]]))


class _Clock:
    """差し替える時計。`now` を進めると、以後の読みはその値を返す。"""

    def __init__(self, now: float = 0.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


def _ticking(clock: _Clock, slept: list) -> Callable[[float], None]:
    """眠った秒だけ時計を進める `sleep`（本物の時間は待たない）。"""

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        clock.now += seconds

    return sleep


def _seen(notices=(), state="running", stalls=(), last=0):
    return Seen(state=state, ended=state in ("completed", "cancelled"), notices=tuple(notices), last_seq=last, stalls=tuple(stalls))


def test_notices_return_every_event_after_the_number_not_only_the_latest():
    events = [
        {"seq": 1, "kind": "created", "row_key": "@plan"},
        {"seq": 2, "kind": "request_opened", "row_key": "request-1"},
        {"seq": 3, "kind": "lane_added", "row_key": "a"},
        {"seq": 4, "kind": "request_opened", "row_key": "request-2"},
    ]
    assert [e["seq"] for e in wait_decide.notices(events, 1)] == [2, 4]
    assert wait_decide.notices(events, 4) == []


def test_a_request_closed_after_it_opened_is_not_returned():
    """止まりを知らせた後にレーンが動き出して閉じたリクエストは、wait に出ない（#2585 の受け入れ条件 2）。"""
    events = [
        {"seq": 2, "kind": "request_opened", "row_key": "request-1"},
        {"seq": 3, "kind": "request_opened", "row_key": "request-2"},
        {"seq": 4, "kind": "request_closed", "row_key": "request-1"},
    ]
    assert [e["row_key"] for e in wait_decide.notices(events, 0)] == ["request-2"]


def test_wait_ends_on_a_notice_an_ended_plan_or_a_new_stall():
    assert not wait_decide.done(_seen(), [])
    assert wait_decide.done(_seen(notices=[{"seq": 2}]), [])
    assert wait_decide.done(_seen(state="cancelled"), [])
    assert wait_decide.done(_seen(stalls=["a/r1"]), [])
    assert not wait_decide.done(_seen(stalls=["a/r1"]), ["a/r1"])


def test_next_wait_carries_the_last_number_and_the_known_stalls():
    got = wait_decide.next_wait("p6", _seen(stalls=["a/r1"], last=7))
    assert got["argv"][1:] == ["lanes", "wait", "p6", "--after", "7", "--known-stalls", "a/r1"]


def test_wait_reads_again_until_something_happens():
    reads = iter([_seen(), _seen(), _seen(notices=[{"seq": 3}], last=3)])
    slept = []
    clock = _Clock()
    seen = wait.wait(lambda _d: next(reads), [], 50, sleep=_ticking(clock, slept), clock=clock)
    assert seen.last_seq == 3 and len(slept) == 2


def test_wait_returns_at_the_deadline_with_the_same_number():
    clock = _Clock()
    seen = wait.wait(lambda _d: _seen(last=5), [], 2, sleep=_ticking(clock, []), clock=clock)
    out = wait.report("p6", seen, [])
    assert out["items"] == [] and out["next"]["argv"][-2:] == ["--after", "5"]


def test_read_seen_finds_the_request_and_the_answer_without_next(opened):
    with store.transaction(opened) as conn:
        pid = plan.create_plan(conn, REPO, _doc(), True)
        view, events = lane.read_plan(conn, pid)
        after = events[-1].seq
        sid = store.create_machine(conn, ("sprint", REPO, "a-r1"), view.lanes["a"].machine_id, None, [])
        lane.start_row(conn, pid, "a", "r1", sid)
        lane.record_answer(conn, sid, {"choice": "approved"})
        key = plan.open_request(conn, pid, {"lane": "a", "kind": "lane_add"}, "レーンを足したい", "organizer")
    later = datetime.now(UTC) + timedelta(seconds=plan.answer_next_grace() + 60)
    with store.transaction(opened) as conn:
        seen = wait.read_seen(conn, pid, after, later)
    assert [n["row_key"] for n in seen.notices] == [key] and seen.stalls == ("a/r1",)
    out = wait.report("p6", seen, [])
    assert out["metrics"]["new_stalls"] == ["a/r1"] and out["next"]["argv"][-1] == "a/r1"


# --- read_seen の現状固定（リファクタリングの前に今の出力を記録する） ------------------------------------


def _plan_and_after(conn):
    pid = plan.create_plan(conn, REPO, _doc(), True)
    _, events = lane.read_plan(conn, pid)
    return pid, events[-1].seq


def test_read_seen_with_nothing_after_the_number_keeps_the_number(opened):
    with store.transaction(opened) as conn:
        pid, after = _plan_and_after(conn)
        seen = wait.read_seen(conn, pid, after, datetime.now(UTC))
    assert seen == Seen(state="running", ended=False, notices=(), last_seq=after, stalls=())


def test_read_seen_returns_every_request_and_the_last_number(opened):
    with store.transaction(opened) as conn:
        pid, after = _plan_and_after(conn)
        k1 = plan.open_request(conn, pid, {"lane": "a", "kind": "lane_add"}, "1 つめ", "organizer")
        k2 = plan.open_request(conn, pid, {"lane": None, "kind": "lane_add"}, "2 つめ", "workflow")
        _, events = lane.read_plan(conn, pid)
        seen = wait.read_seen(conn, pid, after, datetime.now(UTC))
        first_only = wait.read_seen(conn, pid, seen.notices[0]["seq"], datetime.now(UTC))
    assert [(n["kind"], n["row_key"]) for n in seen.notices] == [("request_opened", k1), ("request_opened", k2)]
    assert seen.notices == tuple(e.as_dict() for e in events[-2:])
    assert seen.last_seq == events[-1].seq and seen.state == "running" and seen.ended is False
    assert [n["row_key"] for n in first_only.notices] == [k2] and first_only.last_seq == events[-1].seq


def test_read_seen_does_not_count_an_answer_within_the_grace_as_a_stall(opened):
    with store.transaction(opened) as conn:
        pid, after = _plan_and_after(conn)
        view, _ = lane.read_plan(conn, pid)
        sid = store.create_machine(conn, ("sprint", REPO, "a-r1"), view.lanes["a"].machine_id, None, [])
        lane.start_row(conn, pid, "a", "r1", sid)
        lane.record_answer(conn, sid, {"choice": "approved"})
        seen = wait.read_seen(conn, pid, after, datetime.now(UTC))
    assert seen == Seen(state="running", ended=False, notices=(), last_seq=after, stalls=())


def test_read_seen_of_a_stopped_plan_is_ended_without_a_notice(opened):
    with store.transaction(opened) as conn:
        pid, after = _plan_and_after(conn)
        plan.stop_plan(conn, pid, "やめる")
        seen = wait.read_seen(conn, pid, after, datetime.now(UTC))
    assert seen == Seen(state="cancelled", ended=True, notices=(), last_seq=after, stalls=())


# --- 待ちの知らせと行の終わりの知らせ（#4050 の Task 8・受け入れ条件 11） ------------------------------


def test_lane_held_and_lane_row_ended_are_notices():
    events = [
        {"seq": 2, "kind": "lane_held", "row_key": "b"},
        {"seq": 3, "kind": "lane_row_ended", "row_key": "a"},
        {"seq": 4, "kind": "row_held", "row_key": "r1"},
    ]
    assert [e["seq"] for e in wait_decide.notices(events, 0)] == [2, 3]


def test_wait_returns_a_hold_once_with_the_lane_the_row_and_what_it_waits_for(opened):
    with store.transaction(opened) as conn:
        pid = plan.create_plan(conn, REPO, doc(decl("a", [[1]]), decl("b", [[2]], after=("a",))), True)
        view, events = lane.read_plan(conn, pid)
        after = events[-1].seq
        sids = {}
        for name in ("a", "b"):
            sids[name] = store.create_machine(conn, ("sprint", REPO, f"{name}-r1"), view.lanes[name].machine_id, None, [])
            lane.start_row(conn, pid, name, "r1", sids[name])
        item = lane.HoldItem("実装", "implement", ("a",))
        lane.hold_phases(conn, sids["b"], [item])
        seen = wait.read_seen(conn, pid, after, datetime.now(UTC))
        lane.hold_phases(conn, sids["b"], [item])  # 同じ待ちの打ち直し
        again = wait.read_seen(conn, pid, seen.last_seq, datetime.now(UTC))
    assert [n["kind"] for n in seen.notices] == ["lane_held"]
    body = seen.notices[0]["payload"]
    assert (body["lane"], body["row"], body["waiting"]) == ("b", "r1", {"implement": ["a"]})
    assert again.notices == ()


def test_wait_returns_the_end_of_a_row_whoever_ends_it(opened):
    with store.transaction(opened) as conn:
        pid = plan.create_plan(conn, REPO, doc(decl("a", [[1], [2]])), True)
        view, events = lane.read_plan(conn, pid)
        after = events[-1].seq
        for key, actor in (("r1", "workflow"), ("r2", "conductor")):
            sid = store.create_machine(conn, ("sprint", REPO, f"a-{key}"), view.lanes["a"].machine_id, None, [])
            lane.start_row(conn, pid, "a", key, sid)
            lane.end_row(conn, sid, "completed", actor)
        seen = wait.read_seen(conn, pid, after, datetime.now(UTC))
    ended = [n["payload"]["row"] for n in seen.notices if n["kind"] == "lane_row_ended"]
    assert ended == ["r1", "r2"]


# --- 見守りプロセスが居ないことの知らせ（#4304 の Task 16） ---------------------------------------------


def _run_wait(states, keeper_known=False):
    """見回りの結果の並びを与えて `wait` を回す。並びを読み切った読みが、上限の秒に達する読み。"""
    reads = iter(enumerate(states, 1))
    slept = []
    clock = _Clock()

    def read(_d):
        n, state = next(reads)
        if n == len(states):
            clock.now = 10**6
        return replace(_seen(last=1), keeper=state)

    seen = wait.wait(read, [], 100, sleep=slept.append, clock=clock, keeper_known=keeper_known)
    return seen, len(slept)


def test_keeper_step_returns_whether_to_warn_and_whether_the_flag_stays():
    assert wait_decide.keeper_step("up", False) == (False, False)
    assert wait_decide.keeper_step("up", True) == (False, False)
    assert wait_decide.keeper_step("restarted", True) == (False, False)
    assert wait_decide.keeper_step("down", False) == (True, True)
    assert wait_decide.keeper_step("down", True) == (False, True)
    # 確かめられなかった読みは、警告で返らずフラグをそのまま保つ
    assert wait_decide.keeper_step("busy", True) == (False, True)
    assert wait_decide.keeper_step("busy", False) == (False, False)


def test_a_busy_check_keeps_the_flag_and_does_not_repeat_the_down_warning():
    # 通知済みのまま、確かめられない読みを挟んでも、同じ居ないことで返らない（上限まで待ち、フラグを次の wait へ渡す）
    seen, slept = _run_wait(["down", "busy", "down"], keeper_known=True)
    assert (seen.keeper_warn, seen.keeper_known, slept) == (False, True, 2)
    seen, slept = _run_wait(["busy"], keeper_known=True)
    out = wait.report("p6", seen, [], seen.keeper_known)
    assert out["warnings"] == [] and out["next"]["argv"][-1] == "--keeper-down-known"


def test_a_busy_check_without_the_flag_rechecks_and_warns_when_the_keeper_is_down():
    seen, slept = _run_wait(["busy", "down"])
    assert (seen.keeper_warn, slept) == (True, 1)


def test_wait_of_a_restartable_plan_does_not_return_on_a_restart():
    """起動し直せる計画は居なくなっても `restarted` で、警告では返らない（上限まで待つ）。"""
    seen, slept = _run_wait(["up", "restarted", "up"])
    assert seen.keeper_warn is False
    assert slept == 2


def test_wait_returns_with_a_warning_when_the_keeper_is_down_at_the_start():
    seen, slept = _run_wait(["down"])
    assert (seen.keeper_warn, seen.keeper_known, slept) == (True, True, 0)
    out = wait.report("p6", seen, [], seen.keeper_known)
    assert "p6" in out["warnings"][0] and out["next"]["argv"][-1] == "--keeper-down-known"


def test_wait_returns_when_the_keeper_goes_down_while_waiting_but_not_while_it_is_up():
    seen, slept = _run_wait(["up", "up", "down"])
    assert (seen.keeper_warn, slept) == (True, 2)


def test_wait_with_the_flag_does_not_return_on_a_down_keeper_and_keeps_the_flag():
    reads = iter(["down", "down", "down"])
    clock = _Clock()
    seen = wait.wait(
        lambda _d: replace(_seen(last=1), keeper=next(reads)), [], 2, sleep=_ticking(clock, []), clock=clock, keeper_known=True
    )
    assert (seen.keeper_warn, seen.keeper_known) == (False, True)
    out = wait.report("p6", seen, [], seen.keeper_known)
    assert out["warnings"] == [] and out["next"]["argv"][-1] == "--keeper-down-known"


def test_the_flag_stops_working_once_the_keeper_was_seen_up_and_down_again_returns():
    seen, slept = _run_wait(["down", "up", "down"], keeper_known=True)
    assert (seen.keeper_warn, slept) == (True, 2)
    seen, _ = _run_wait(["up"], keeper_known=True)
    out = wait.report("p6", seen, [], seen.keeper_known)
    assert "--keeper-down-known" not in out["next"]["argv"] and out["warnings"] == []


# --- 待ちの上限の秒の中の混雑の吸収（#5550 の条件 4） -------------------------------------------------


def _busy():
    return store.StoreBusy("ステートマシンの DB の書き込みが 30 秒を超えて待った: database is locked")


def _absorbed(call, clock, slept=None, deadline=10):
    return store_defer.absorbed(call, deadline=deadline, clock=clock, sleep=_ticking(clock, [] if slept is None else slept), interval=2)


def test_absorbed_returns_the_value_and_none_as_it_is():
    clock = _Clock()
    assert _absorbed(lambda _d: 7, clock) == 7
    assert _absorbed(lambda _d: None, clock) is None


def test_absorbed_reads_again_after_a_busy_read_before_the_deadline():
    reads = iter([_busy(), 7])
    slept: list[float] = []

    def call(_d):
        got = next(reads)
        if isinstance(got, Exception):
            raise got
        return got

    assert _absorbed(call, _Clock(5), slept) == 7 and slept == [2]


def test_absorbed_raises_a_busy_read_received_after_the_deadline_even_if_it_started_before():
    clock = _Clock(9)
    calls: list[float] = []

    def call(d):
        calls.append(d)
        clock.now = 11  # 期限の直前に始めた読みが、期限の後に混雑を返す
        raise _busy()

    with pytest.raises(store.StoreBusy):
        _absorbed(call, clock)
    assert len(calls) == 1


def test_absorbed_does_not_start_a_new_read_once_the_sleep_reaches_the_deadline():
    """期限の直前に受けた混雑の後、眠って期限に達したら新しい読みを始めず、最後に受けた StoreBusy を返す。"""
    clock = _Clock(9.5)
    last = _busy()
    calls: list[float] = []
    slept: list[float] = []

    def call(d):
        calls.append(d)
        raise last

    with pytest.raises(store.StoreBusy) as got:
        _absorbed(call, clock, slept)
    assert got.value is last and len(calls) == 1 and slept == [0.5]


def test_absorbed_never_sleeps_a_negative_time_when_the_deadline_passes_between_clock_reads():
    """混雑を受けた後に時計を読むたびに期限へ近づいても、眠る秒は負にならず、期限なら StoreBusy で返す。"""
    reads = iter([0, 9.9, 10.1])  # 読みの期限の計算・期限の判定・眠る秒の計算（旧実装）の順に読む

    def clock():
        return next(reads, 10.1)

    def call(_d):
        raise _busy()

    def sleep(seconds):
        assert seconds >= 0, seconds

    with pytest.raises(store.StoreBusy):
        store_defer.absorbed(call, deadline=10, clock=clock, sleep=sleep, interval=2)


def test_absorbed_passes_a_read_deadline_capped_at_the_wait_deadline_plus_the_busy_timeout(monkeypatch):
    """読みの期限は、差し替えた時計でなく store.read が比べる time.monotonic() の時刻で渡す。"""
    busy = limits.seconds(store.BUSY_TIMEOUT)
    monkeypatch.setattr(store_defer.time, "monotonic", lambda: 1000.0)
    got: list[float] = []
    _absorbed(got.append, _Clock(0))
    _absorbed(got.append, _Clock(25))
    assert got == [1000 + busy, 1000 - 15 + busy]


def test_absorbed_lets_other_errors_through_before_and_after_the_deadline():
    def call(_d):
        raise ValueError("壊れた")

    for now in (0, 20):
        with pytest.raises(ValueError):
            _absorbed(call, _Clock(now))


def test_wait_reads_again_after_a_busy_read_and_returns_the_notice():
    """1 回目の読みが混雑し、2 回目で知らせが出る。混雑の回は見守りの状態を通さず、眠る秒は期限までの残りを越えない。"""
    clock = _Clock()
    reads = iter([_busy(), replace(_seen(notices=[{"seq": 3}], last=3), keeper="down")])
    slept: list[float] = []

    def read(_d):
        got = next(reads)
        if isinstance(got, Exception):
            raise got
        return got

    seen = wait.wait(read, [], 100, sleep=slept.append, clock=clock, keeper_known=True)
    assert seen.last_seq == 3 and seen.keeper_known is True
    assert slept == [limits.value(wait.POLL, "interval")]


def test_wait_sleeps_no_longer_than_the_rest_of_the_wait_and_ends_with_store_busy_at_the_deadline():
    """期限の直前に受けた混雑の後は残りの秒だけ眠り、期限に達したら読み直さずに StoreBusy で返す。"""
    clock = _Clock()
    calls: list[float] = []
    slept: list[float] = []

    def read(d):
        calls.append(d)
        clock.now = 99.5
        raise _busy()

    with pytest.raises(store.StoreBusy):
        wait.wait(read, [], 100, sleep=_ticking(clock, slept), clock=clock)
    assert slept == [0.5] and len(calls) == 1


def test_wait_ends_with_store_busy_when_the_busy_read_comes_after_the_deadline():
    clock = _Clock()

    def read(_d):
        clock.now = 101
        raise _busy()

    with pytest.raises(store.StoreBusy):
        wait.wait(read, [], 100, sleep=lambda _s: None, clock=clock)


def test_lanes_wait_goes_on_after_one_busy_read(repo, capsys, tmp_path, monkeypatch):
    """`ndf lanes wait` の読み直しが 1 回混雑しても終了コード 75 で終わらず、次の読みで結果を返す。"""
    code, out = _cli(capsys, "init", _plan_file(tmp_path / "plan.json", doc(decl("a", [[1]]), rules=["develop へ出す"])))
    assert code == 0, out
    monkeypatch.setattr(keep, "ensure", lambda *_a, **_k: ("down", None))
    monkeypatch.setattr(wait, "wait", functools.partial(wait.wait, sleep=lambda _s: None))
    real = store.read
    busy = iter([True])

    def flaky(st, body, deadline=None):
        if "_cmd_wait" in body.__qualname__ and next(busy, False):
            raise _busy()
        return real(st, body, deadline)

    monkeypatch.setattr(store, "read", flaky)
    code, out = _cli(capsys, "wait", out["metrics"]["plan"])
    assert code == 0 and out["status"] == "ok", out
    assert next(busy, None) is None
