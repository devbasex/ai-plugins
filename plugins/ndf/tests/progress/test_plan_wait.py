"""オーガナイザーの `ndf lanes wait`（#3097・SF9 の待ちの結果のルート、3346-5 の止まりの知らせ）。"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

from ndf.progress import lane, plan, store
from ndf.progress.plan import wait, wait_decide
from ndf.progress.plan.wait_decide import Seen
from plan_decls import REPO, decl, doc


def _doc():
    return doc(decl("a", [[1]]))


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
    clock = iter(range(100))
    seen = wait.wait(lambda: next(reads), [], 50, sleep=slept.append, clock=lambda: next(clock))
    assert seen.last_seq == 3 and len(slept) == 2


def test_wait_returns_at_the_deadline_with_the_same_number():
    clock = iter([0, 0, 1, 2, 3])
    seen = wait.wait(lambda: _seen(last=5), [], 2, sleep=lambda s: None, clock=lambda: next(clock))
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
    reads = iter(states)
    slept = []
    ticks = iter([0] * len(states) + [10**6])
    seen = wait.wait(
        lambda: replace(_seen(last=1), keeper=next(reads)),
        [],
        100,
        sleep=slept.append,
        clock=lambda: next(ticks),
        keeper_known=keeper_known,
    )
    return seen, len(slept)


def test_keeper_step_returns_whether_to_warn_and_whether_the_flag_stays():
    assert wait_decide.keeper_step("up", False) == (False, False)
    assert wait_decide.keeper_step("up", True) == (False, False)
    assert wait_decide.keeper_step("restarted", True) == (False, False)
    assert wait_decide.keeper_step("down", False) == (True, True)
    assert wait_decide.keeper_step("down", True) == (False, True)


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
    clock = iter([0, 0, 1, 2])
    seen = wait.wait(
        lambda: replace(_seen(last=1), keeper=next(reads)), [], 2, sleep=lambda s: None, clock=lambda: next(clock), keeper_known=True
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


# --- 保存先の移行に当たって読まなかった回（#5101） ---------------------------------------------------


SKIPPED = replace(_seen(state="", last=5), skipped=True)


def _skipping(reads, known=()):
    """`reads` を順に返す `wait`。見守りが居ないことは通知済みで、番号 5 の後を待つ。"""
    got, clock = iter(reads), iter([0] * len(reads) + [10**6])
    return wait.wait(lambda: next(got), list(known), 100, sleep=lambda s: None, clock=lambda: next(clock), keeper_known=True)


def test_a_skipped_read_keeps_the_keeper_flag_so_the_same_stop_is_not_told_again():
    down = replace(_seen(last=5), keeper="down")
    seen = _skipping([SKIPPED, down, SKIPPED])
    assert (seen.keeper_warn, seen.keeper_known, seen.state) == (False, True, "running")


def test_a_wait_that_could_never_read_returns_the_given_number_stalls_and_flag():
    seen = _skipping([SKIPPED, SKIPPED], known=["a/r1"])
    out = wait.report("p6", seen, ["a/r1"], seen.keeper_known)
    assert out["next"]["argv"][4:] == ["--after", "5", "--known-stalls", "a/r1", "--keeper-down-known"]
    assert out["items"] == [] and out["warnings"] == [] and out["metrics"]["new_stalls"] == []
