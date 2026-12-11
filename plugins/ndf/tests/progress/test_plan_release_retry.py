"""まとめたリリースの承認の後のマージの実行し直し（#5119 の決定 6）: 実行の結び付け・本番へ入ったかの判定・`next_settle` の判定表・
実行し直しと止まりの中身。git・GitHub・workflow の呼び出しは `Ports` で差し替える。"""

from __future__ import annotations

import pytest
import release_fakes
from release_fakes import OWN_RUN, close_request, place, read_plan
from release_fakes import answered as _answered
from release_fakes import land as _land
from release_fakes import settle_hub as _settle_hub

from ndf.progress import model, store
from ndf.progress import plan as table
from ndf.progress.plan import release_assemble as ra
from ndf.progress.plan import release_shared as shared
from ndf.progress.plan import release_settle as rs


@pytest.fixture
def where(progress_url, root, opened):
    return place(progress_url, root, opened)


# --- next_settle --------------------------------------------------------------------------------------

MOVED = {"request-1": "#10 の HEAD が a から b へ動いた"}
BASE = {
    "open": True,
    "answer": "approved",
    "dispatched": False,
    "landed": rs.UNKNOWN,
    "recordable": False,
    "post_done": False,
    "run_state": None,
    "to_record": True,
    "stale": False,
    "dequeued": False,
    "closed": False,
    "attempts": 0,
    "limit": 3,
    "entered": False,
}
# 起動した実行が終わり、本番へ入っていない（実行し直しの候補）
RETRY = {"dispatched": True, "attempts": 1, "run_state": rs.DONE, "landed": rs.NOT_LANDED}
# 本番へ入り、記録の材料と後処理がそろった
LANDED_DONE = {"landed": rs.LANDED, "recordable": True, "post_done": True}


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({}, "merge"),
        ({"dispatched": True, "attempts": 1, "run_state": rs.RUNNING}, "wait"),
        ({**RETRY, "landed": rs.UNKNOWN}, "wait"),
        ({**RETRY}, "merge"),
        ({**RETRY, "run_state": rs.UNSENT}, "merge"),
        ({**RETRY, "stale": True}, "stuck"),
        ({**RETRY, "dequeued": True}, "stuck"),
        ({**RETRY, "closed": True}, "stuck"),
        # 上限は実行が終わってから判定する。上限ちょうどの実行が動いている間は待つ
        ({**RETRY, "attempts": 3}, "stuck"),
        ({**RETRY, "attempts": 3, "run_state": rs.RUNNING}, "wait"),
        ({**RETRY, "attempts": 2}, "merge"),
        # 識別子の無い前のバージョンの起動は、反映の有無によらず人が実行を確かめるまで止める（r7-1〜r7-5）
        # キューが処理している間（unknown）は待ち、人にしか決められない状態になってから止める（r8-4・r8-6）
        ({**RETRY, "run_state": rs.UNLINKED, "cancelled_run": 0, "landed": rs.UNKNOWN}, "wait"),
        ({**RETRY, "run_state": rs.UNLINKED, "cancelled_run": 0}, "stuck"),
        # 前のバージョンの起動の PR が本番へ入らずに開いていなければ、再開の後（unsent・running）でも待たずに止める（r10-1）
        ({**RETRY, "run_state": rs.UNSENT, "landed": rs.UNKNOWN, "entered": True, "unreachable": True}, "stuck"),
        ({**RETRY, "run_state": rs.RUNNING, "landed": rs.UNKNOWN, "entered": True, "unreachable": True}, "stuck"),
        # 本番の外へのマージなど、開いていない PR の反映を確かめられないときは待ち続けずに止める（r9-3・r9-4）
        ({**RETRY, "run_state": rs.UNLINKED, "cancelled_run": 0, "landed": rs.UNKNOWN, "entered": True}, "stuck"),
        ({**RETRY, **LANDED_DONE, "post_done": False, "run_state": rs.UNLINKED, "cancelled_run": 0}, "stuck"),
        # 反映済みでも、後処理（実行の成功）が欠ければ記録へ進まずに実行し直す
        ({**RETRY, **LANDED_DONE}, "record"),
        ({**RETRY, **LANDED_DONE, "post_done": False}, "merge"),
        # 反映と後処理の成功を観測した後は、記録の材料を待つだけで実行し直さず、上限でも止めない（r1-3・r1-4）
        ({**RETRY, **LANDED_DONE, "recordable": False}, "wait"),
        ({**RETRY, **LANDED_DONE, "recordable": False, "attempts": 3}, "wait"),
        # 人か確かめられない主体の取り消しは、反映の有無によらず止める（r1-6）
        ({**RETRY, "cancelled_run": True}, "stuck"),
        ({**RETRY, **LANDED_DONE, "post_done": False, "cancelled_run": True}, "stuck"),
        ({**RETRY, **LANDED_DONE, "post_done": False, "attempts": 3}, "stuck"),
        ({**RETRY, **LANDED_DONE, "post_done": False, "run_state": rs.RUNNING}, "wait"),
        # 反映済みでは、証跡が古くても止めない（入れた分は記録の前の判定が決める）
        ({**RETRY, **LANDED_DONE, "stale": True}, "record"),
        # 起動の記録の無いまま開いていない PR（ほかの手で入れた・人が閉じた）へは起動せず、記録の材料を待つ
        ({**LANDED_DONE}, "record"),
        ({"landed": rs.LANDED, "recordable": True, "entered": True}, "record"),
        ({"landed": rs.LANDED, "entered": True}, "wait"),
        # 本番へ入らないまま開いていない PR は、起動の前でも待たずに止める（PR 5319 の r1-5）
        ({"landed": rs.NOT_LANDED, "closed": True, "entered": True, "unreachable": True}, "stuck"),
        ({"landed": rs.UNKNOWN, "entered": True, "unreachable": True}, "stuck"),
        ({**RETRY, "landed": rs.UNKNOWN, "entered": True, "unreachable": True}, "stuck"),
        ({"answer": "rejected"}, "record"),
        ({**RETRY, **LANDED_DONE, "to_record": False}, "close"),
        ({"answer": "rejected", "to_record": False}, "cleanup"),
        ({"open": False}, "done"),
        ({"open": False, "answer": "rejected"}, "done"),
        ({"answer": None}, "wait"),
        ({"answer": None, **LANDED_DONE}, "wait"),
        # I6: 質問の間とマージの起動の前、実行し直しの候補で HEAD が動いたら取り下げる。反映済み・実行中・却下では取り下げない
        ({"answer": None, "moved": MOVED}, "withdraw"),
        ({"moved": MOVED}, "withdraw"),
        ({"moved": {}}, "merge"),
        ({**RETRY, "moved": MOVED}, "withdraw"),
        ({**RETRY, "landed": rs.UNKNOWN, "moved": MOVED}, "wait"),
        # 起動の後は、安全に実行し直せる候補でだけ取り下げる。実行中・除外・閉じた PR・取り消し・上限では取り下げない（r1-7）
        ({**RETRY, "closed": True, "run_state": rs.RUNNING, "moved": MOVED}, "wait"),
        ({**RETRY, "closed": True, "moved": MOVED}, "stuck"),
        ({**RETRY, "dequeued": True, "moved": MOVED}, "stuck"),
        ({**RETRY, "cancelled_run": True, "moved": MOVED}, "stuck"),
        ({**RETRY, "attempts": 3, "moved": MOVED}, "stuck"),
        ({"moved": MOVED, **LANDED_DONE}, "record"),
        ({"moved": MOVED, "answer": "rejected"}, "record"),
        ({"moved": MOVED, "open": False}, "done"),
    ],
)
def test_next_settle_follows_the_table(changes, expected):
    assert rs.next_settle({**BASE, **changes}) == expected


# --- マージの実行の結び付けと、本番へ入ったかの判定（判断。純粋。#5119 の決定 6） ------------------------------------------


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("ndf merge pr=900 approval= dispatch=d1", True),
        ("ndf merge pr=900 approval=123 dispatch=d1", True),
        ("ndf merge pr=901 approval= dispatch=d1", False),
        ("ndf merge pr=90 approval= dispatch=d1", False),
        ("ndf merge pr=900 approval= dispatch=d2", False),
        ("ndf merge pr=900 approval= dispatch=d11", False),
        ("ndf merge pr=900 approval=x dispatch=d1", False),
        ("Release CD (workflow_dispatch merge)", False),
    ],
)
def test_5119_a_merge_run_is_matched_by_the_pr_and_the_dispatch_in_its_title(title, expected):
    assert rs.merge_run_matches(title, 900, "d1") is expected


def _run(status="completed", conclusion="success", dispatch="d1", run_id=30, pr=900):
    title = f"ndf merge pr={pr} approval= dispatch={dispatch}"
    return {"id": run_id, "status": status, "conclusion": conclusion, "display_title": title, "html_url": f"u{run_id}"}


WITH_ID = {"step": "merge", "after": 20, "at": "n1", "attempt": 1, "dispatch": "d1"}
WITHOUT_ID = {"step": "merge", "after": 20, "at": "n1"}


@pytest.mark.parametrize(
    ("dispatched", "runs", "overdue", "expected"),
    [
        (WITH_ID, [_run()], False, ("done", "u30", True, None)),
        (WITH_ID, [_run(conclusion="failure")], False, ("done", "u30", False, None)),
        (WITH_ID, [_run(conclusion="cancelled")], False, ("done", "u30", False, 30)),
        (WITH_ID, [_run(status="in_progress", conclusion=None)], True, ("running", "u30", False, None)),
        (WITH_ID, [], False, ("running", None, False, None)),
        (WITH_ID, [], True, ("unsent", None, False, None)),
        # 別の起動の実行は結び付けない（終わっていても、合う実行が無ければ起動未成立か待ち）
        (WITH_ID, [_run(dispatch="d0")], True, ("unsent", None, False, None)),
        (
            WITH_ID,
            [{**_run(), "display_title": None, "name": "ndf merge pr=900 approval= dispatch=d1"}],
            True,
            ("unsent", None, False, None),
        ),
        # 識別子の無い記録（前の NDF のバージョンの起動）は、実行を名前でも時刻でも推測せず、特定できない実行の取り消しとして扱う。
        # 知らせを閉じただけ（resumed）では進めず、--resume-run 0 の明示の再開の後だけ起動未成立にする（r7-1〜r7-5・r8-1・r8-2）
        (WITHOUT_ID, [_run(dispatch=""), _run(run_id=31, status="in_progress", conclusion=None)], False, ("unlinked", None, False, 0)),
        (WITHOUT_ID, [], True, ("unlinked", None, False, 0)),
        ({**WITHOUT_ID, "resumed": True}, [], True, ("unlinked", None, False, 0)),
        # 再開の後も実行を断定せず、一覧への反映の上限を過ぎ、本番ブランチの実行がすべて終わるまで待つ（r9-1）
        ({**WITHOUT_ID, "resumed": True, "resumed_run": 0}, [], False, ("running", None, False, None)),
        (
            {**WITHOUT_ID, "resumed": True, "resumed_run": 0},
            [_run(run_id=32, dispatch="", status="in_progress", conclusion=None)],
            True,
            ("running", None, False, None),
        ),
        (
            {**WITHOUT_ID, "resumed": True, "resumed_run": 0},
            [_run(run_id=32, dispatch="", conclusion="cancelled")],
            True,
            ("unsent", None, False, None),
        ),
        # 表示名から別の PR か識別子のある起動のマージと分かる実行は待たない。名前から外せない実行は待つ（r10-2）
        (
            {**WITHOUT_ID, "resumed": True, "resumed_run": 0},
            [
                _run(run_id=32, pr=901, dispatch="", status="in_progress", conclusion=None),
                _run(run_id=33, status="queued", conclusion=None),
            ],
            True,
            ("unsent", None, False, None),
        ),
        (
            {**WITHOUT_ID, "resumed": True, "resumed_run": 0},
            [{**_run(run_id=32, status="in_progress", conclusion=None), "display_title": "ndf release"}],
            True,
            ("running", None, False, None),
        ),
    ],
)
def test_5119_the_dispatch_state_links_only_runs_of_the_same_dispatch(dispatched, runs, overdue, expected):
    assert rs.dispatch_state(dispatched, runs, 900, overdue) == expected


OPEN = {"state": "open", "head": "c1", "landing_commit": None}


@pytest.mark.parametrize(
    ("pull", "state", "queued", "dequeued", "expected"),
    [
        ({"state": "merged", "head": "c1", "landing_commit": "m1"}, None, None, None, "landed"),
        ({"state": "closed", "head": "c1", "landing_commit": "c1"}, "done", None, None, "landed"),
        ({"state": "closed", "head": "c1", "landing_commit": None}, "done", None, None, "not_landed"),
        (OPEN, "done", False, False, "not_landed"),
        (OPEN, "unsent", False, True, "not_landed"),
        (OPEN, "done", True, None, "unknown"),
        (OPEN, "running", False, None, "unknown"),
        (OPEN, None, None, None, "unknown"),
        (None, "done", False, False, "unknown"),
    ],
)
def test_5119_landing_tells_landed_not_landed_and_unknown(pull, state, queued, dequeued, expected):
    assert rs.landing(pull, state, queued, dequeued) == expected


def test_5119_a_human_closed_pull_stops_after_the_merge_ran(opened, where):
    pid = where["plan_id"]
    hub = _settle_hub()
    _first, ready, _sid = _answered(opened, where, hub)
    rs.advance_settle(where, ready, hub.ports())
    hub.runs = [hub.merge_run(conclusion="failure")]
    hub.pulls[900] = {"state": "closed", "head": "c1"}
    got = rs.advance_settle(where, ready, hub.ports())
    body = read_plan(opened, pid).requests[got["request"]].body
    assert body["landed"] == "not_landed" and "閉じられた" in body["reason"]


def test_5119_a_pull_landed_by_squash_after_the_merge_is_recorded(opened, where):
    """`strict` の squash で閉じて入れた PR は、マージ済みでなくても反映済み（`landed`）として記録へ進む。"""
    hub = _settle_hub()
    _first, ready, _sid = _answered(opened, where, hub)
    rs.advance_settle(where, ready, hub.ports())
    _land(hub)
    hub.pulls[900] = {"state": "closed", "head": "c1"}
    hub.runs = [hub.merge_run()]
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "record"


# --- 実行し直しと止まり（advance_settle） ---


def _limited(monkeypatch, limit=2):
    monkeypatch.setattr(rs, "attempt_limit", lambda: limit)


def _merges(hub):
    """マージの起動の入力（組み立ての起動を除く）。"""
    return [d for d in hub.dispatched if d["step"] == "merge"]


def test_5119_a_failed_merge_run_is_dispatched_again_up_to_the_limit_then_release_stuck_carries_only_the_facts(opened, where, monkeypatch):
    pid = where["plan_id"]
    _limited(monkeypatch)
    hub = _settle_hub()
    # スプリントの PR #10 は組み立ての前にマージ済み（止まりの中身の `prs` に載る）
    hub.pulls[10] = {"state": "merged", "head": "h10", "landed": True, "merge_commit": "m0"}
    first, ready, _sid = _answered(opened, where, hub, extra={"prs": [10]})
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "merge"
    # 実行が失敗で終わり、PR は開いたままキューにも無い（not_landed）。人を呼ばずに同じ merge を実行し直す
    hub.runs = [hub.merge_run(conclusion="failure")]
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "merge"
    assert read_plan(opened, pid).requests[ready].dispatched["attempt"] == 2
    assert [d["dispatch"] for d in _merges(hub)] == ["d1", "d2"]
    # 上限ちょうどの実行が動いている間は止めない
    hub.runs = [hub.merge_run(run_id=31, status="in_progress", conclusion=None)]
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "wait"
    # 前の起動の実行（d1）の URL は載せず、結び付けた実行（d2）の URL だけを載せる
    hub.runs = [
        {**hub.merge_run(run_id=31, conclusion="failure")},
        {**hub.merge_run(run_id=29, conclusion="failure"), "display_title": "ndf merge pr=900 approval= dispatch=d1"},
    ]
    got = rs.advance_settle(where, ready, hub.ports())
    stuck = read_plan(opened, pid).requests[got["request"]].body
    facts = {k: stuck[k] for k in rs.STUCK_FACTS}
    run_url = "https://github.example/runs/31"
    assert facts == {"prs": [10], "landed": "not_landed", "dequeued": False, "run_url": run_url, "attempts": 2, "cancelled_run": None}
    assert (stuck["kind"], stuck["step"], stuck["ready"], stuck["batch"]) == (ra.RELEASE_STUCK, "merge", ready, [first])
    assert set(stuck) == {"kind", "step", "reason", "ready", "generation", "batch", "pr", "branch", "recorded_head", *rs.STUCK_FACTS}
    assert len([c for c in hub.calls if c[0] == "dispatch"]) == 2
    # 止まりを閉じると回数は 1 に戻るが、識別子は前の起動と重ならない（起動の記録は残り、前の実行の結果から実行し直す）
    close_request(opened, pid, got["request"])
    assert read_plan(opened, pid).requests[ready].dispatched["dispatch"] == "d2"
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "merge"
    again = read_plan(opened, pid).requests[ready].dispatched
    assert (again["attempt"], again["dispatch"]) == (1, "d3")


def test_pr_5319_the_approval_id_recorded_with_the_answer_is_passed_to_every_merge_dispatch(opened, where):
    """r1-2: `merge_on: dispatch` の CD は承認の ID を必須にする。回答の記録に写した承認の ID（`ndf lanes request answer` が
    `release-steps answer` の結果から写す）を、初回の起動と実行し直しの両方へ渡す。ID の無い回答では入力に足さない（ほかのテスト）。"""
    pid = where["plan_id"]
    hub = _settle_hub()
    first, _sid = release_fakes.sprint_lane(opened, pid, None)
    ready = release_fakes.ready_to_ask(opened, where, hub, first)
    with store.transaction(opened) as conn:
        table.answer_request(conn, pid, ready, table.RequestAnswer("approved", "利用者の回答", "human", approval=4321))
    hub.calls.clear()
    hub.bump, hub.runs, hub.latest = None, [], 20
    assert read_plan(opened, pid).requests[ready].answer["approval"] == 4321
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "merge"
    hub.runs = [hub.merge_run(conclusion="failure")]
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "merge"
    assert [(d["dispatch"], d["approval"]) for d in _merges(hub)] == [("d1", 4321), ("d2", 4321)]


def test_5119_a_merge_landed_but_whose_run_failed_after_it_is_merged_again_before_recording(opened, where):
    """反映済みでリリース記録もそろっても、実行が後処理（ベースブランチへ戻す処理）の失敗で終われば、記録へ進まずに merge を実行し直す。"""
    pid = where["plan_id"]
    hub = _settle_hub()
    first, ready, _sid = _answered(opened, where, hub)
    rs.advance_settle(where, ready, hub.ports())
    _land(hub)
    hub.runs = [hub.merge_run(conclusion="failure")]
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "merge"
    assert read_plan(opened, pid).requests[first].release is None
    hub.runs = [hub.merge_run(run_id=31)]
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "record"


def test_5119_a_merge_whose_dispatch_was_refused_is_recorded_and_dispatched_again_once_it_is_overdue(opened, where):
    pid = where["plan_id"]
    hub = _settle_hub()
    _first, ready, _sid = _answered(opened, where, hub)

    def down(inputs):
        raise shared.PortError("workflow を起動できない")

    got = rs.advance_settle(where, ready, hub.ports()._replace(dispatch=down))
    assert (got["ok"], got["step"]) == (True, "merge") and "workflow を起動できない" in got["detail"]
    view = read_plan(opened, pid)
    assert view.requests[ready].dispatched["dispatch"] == "d1"
    assert not any(r.body.get("kind") == ra.RELEASE_STUCK for r in view.requests.values())
    # 合う実行が現れない間は待ち、一覧の待ちの上限を過ぎたら起動未成立として実行し直す（知らせは開かない）
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "wait"
    hub.late = True
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "merge"
    view = read_plan(opened, pid)
    assert view.requests[ready].dispatched["attempt"] == 2
    assert not any(r.body.get("kind") in (ra.RELEASE_STUCK, shared.RELEASE_WAITING) for r in view.requests.values())


def test_5119_the_merge_dispatch_is_recorded_before_it_is_sent(opened, where):
    pid = where["plan_id"]
    hub = _settle_hub()
    _first, ready, _sid = _answered(opened, where, hub)
    seen = []
    ports = hub.ports()

    def send(inputs):
        seen.append(read_plan(opened, pid).requests[ready].dispatched)
        return ports.dispatch(inputs)

    rs.advance_settle(where, ready, ports._replace(dispatch=send))
    # 組み立ての起動が送る前に時計を 1 回読む（PR 5319 の r1-4）ので、マージの起動の時刻は n2
    assert seen == [{"step": "merge", "after": 20, "at": "n2", "attempt": 1, "dispatch": "d1"}]
    assert _merges(hub) == [{"step": "merge", "pr": 900, "dispatch": "d1"}]


def test_5119_a_workflow_without_the_dispatch_input_is_not_dispatched_and_release_stuck_asks_to_migrate(opened, where):
    """承認の後に本番ブランチの workflow が入力 `dispatch` を失ったら、実行を起動に結び付けられないので、起動せずに移行を案内して止める
    （r3-4。承認の前の確かめは組み立てが行う）。移行して閉じれば起動する。"""
    pid = where["plan_id"]
    hub = _settle_hub()
    _first, ready, _sid = _answered(opened, where, hub)
    hub.inputs = frozenset({"step", "pr"})
    got = rs.advance_settle(where, ready, hub.ports())
    view = read_plan(opened, pid)
    assert got["step"] == "stuck" and _merges(hub) == [] and view.requests[ready].dispatched is None
    assert view.requests[got["request"]].body["reason"] == rs.UNBOUND_WORKFLOW
    hub.inputs = frozenset({"step", "pr", "dispatch"})
    close_request(opened, pid, got["request"])
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "merge"
    assert _merges(hub) == [{"step": "merge", "pr": 900, "dispatch": "d1"}]


@pytest.mark.parametrize("landed", [True, False])
def test_5119_a_dispatch_recorded_without_an_identifier_stops_until_a_person_resumes_it(opened, where, landed):
    """識別子の無い、前の NDF のバージョンの起動の記録は、実行の一覧を読まない（成功・取り消し・組み立ての実行から推測しない）。キューが
    処理している間は待ち、外れてから人へ戻す。知らせを閉じるだけでは起動し直さず、--resume-run 0 の明示の再開の後に識別子を付けて
    起動し直し、その実行の成功で後処理を確かめる（r7-1〜r7-5・r8-1・r8-2・r8-4・r8-6）。"""
    pid = where["plan_id"]
    hub = _settle_hub()
    first, ready, _sid = _answered(opened, where, hub)
    with store.transaction(opened) as conn:
        draft = model.EventDraft("release_dispatched", shared.ACTOR, ready, payload={"step": "merge", "after": 20, "at": "n0"})
        table._append(conn, pid, [draft])
    hub.runs = [
        {**OWN_RUN, "id": 30},
        hub.merge_run(run_id=31, conclusion="cancelled"),
        hub.merge_run(run_id=32, status="in_progress", conclusion=None),
    ]
    hub.listed_after.clear()
    if not landed:
        hub.queued = {900}
        assert rs.advance_settle(where, ready, hub.ports())["step"] == "wait"
        hub.queued = set()
    else:
        _land(hub)
    got = rs.advance_settle(where, ready, hub.ports())
    assert got["step"] == "stuck" and _merges(hub) == [] and hub.listed_after == [] and hub.dequeue_calls == []
    stuck = read_plan(opened, pid).requests[got["request"]].body
    assert stuck["reason"] == rs.UNLINKED_DISPATCH and stuck["cancelled_run"] == rs.UNKNOWN_RUN
    # 知らせを閉じるだけでは起動し直さない
    close_request(opened, pid, got["request"])
    again = rs.advance_settle(where, ready, hub.ports())
    assert again["step"] == "stuck" and _merges(hub) == []
    close_request(opened, pid, again["request"], resume_run=rs.UNKNOWN_RUN)
    # 再開の後も、一覧への反映の上限までと、本番ブランチの実行（32）が動いている間は起動しない（r9-1）。上限までは一覧を読まない（r10-3）
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "wait" and hub.listed_after == []
    hub.late = True
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "wait" and _merges(hub) == []
    hub.runs = [{**OWN_RUN, "id": 30}, hub.merge_run(run_id=31, conclusion="cancelled"), hub.merge_run(run_id=32)]
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "merge"
    assert read_plan(opened, pid).requests[ready].dispatched["dispatch"] == "d1"
    if landed:
        assert read_plan(opened, pid).requests[first].release is None
        hub.runs = [hub.merge_run(run_id=33)]
        assert rs.advance_settle(where, ready, hub.ports())["step"] == "record"


def test_5119_a_dispatch_without_an_identifier_whose_pull_missed_production_is_not_resumed(opened, where):
    """前のバージョンの起動で、承認の対象の PR が本番の外へマージされたときは、理由と組み直しを示して止め、--resume-run 0 の再開を受けない
    （再開しても本番へ入らず待ち続けるため。r10-1）。"""
    pid = where["plan_id"]
    hub = _settle_hub()
    _first, ready, _sid = _answered(opened, where, hub)
    with store.transaction(opened) as conn:
        draft = model.EventDraft("release_dispatched", shared.ACTOR, ready, payload={"step": "merge", "after": 20, "at": "n0"})
        table._append(conn, pid, [draft])
    hub.pulls[900] = {"state": "merged", "head": "c1", "merge_commit": "m9"}
    hub.off_production = {"m9"}
    got = rs.advance_settle(where, ready, hub.ports())
    stuck = read_plan(opened, pid).requests[got["request"]].body
    assert got["step"] == "stuck" and stuck["reason"] == rs.UNREACHABLE_PULL and stuck["cancelled_run"] is None
    with pytest.raises(model.Refused):
        close_request(opened, pid, got["request"], resume_run=rs.UNKNOWN_RUN)
    assert _merges(hub) == []


def test_5119_two_observations_of_the_same_state_send_one_merge(opened, where):
    pid = where["plan_id"]
    hub = _settle_hub()
    _first, ready, _sid = _answered(opened, where, hub)
    request = read_plan(opened, pid).requests[ready]
    assert rs._dispatch_merge(where, request, None, hub.ports())["step"] == "merge"
    assert rs._dispatch_merge(where, request, None, hub.ports())["stale"] is True
    assert len(_merges(hub)) == 1 and read_plan(opened, pid).requests[ready].dispatched["dispatch"] == "d1"


def test_5119_a_pull_in_the_queue_or_a_running_merge_waits_and_reads_no_dequeue_event(opened, where):
    hub = _settle_hub()
    _first, ready, _sid = _answered(opened, where, hub)
    rs.advance_settle(where, ready, hub.ports())
    # PR とキューは観測ごとに同じ 1 回の照会で読む（r3-8）。除外のイベントは、実行中・キューにある間は読まない
    hub.queue_calls.clear()
    hub.runs = [hub.merge_run(status="in_progress", conclusion=None)]
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "wait"
    assert hub.queue_calls == [900] and hub.dequeue_calls == []
    hub.runs = [hub.merge_run(conclusion="failure")]
    hub.queued.add(900)
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "wait"
    assert hub.queue_calls == [900, 900] and hub.dequeue_calls == []
    assert len(_merges(hub)) == 1


def test_5119_a_pull_the_queue_removed_after_the_dispatch_opens_release_stuck(opened, where):
    pid = where["plan_id"]
    hub = _settle_hub()
    _first, ready, _sid = _answered(opened, where, hub)
    rs.advance_settle(where, ready, hub.ports())
    hub.runs = [hub.merge_run(conclusion="failure")]
    hub.dequeued.add(900)
    got = rs.advance_settle(where, ready, hub.ports())
    body = read_plan(opened, pid).requests[got["request"]].body
    assert (body["landed"], body["dequeued"], body["attempts"]) == ("not_landed", True, 1)
    # 除外のイベントは、起動の時刻より後を読む
    assert hub.dequeue_calls == [(900, "n2")] and len(_merges(hub)) == 1


def test_5119_a_stale_approval_after_a_failed_merge_opens_release_stuck(opened, where):
    pid = where["plan_id"]
    hub = _settle_hub()
    _first, ready, _sid = _answered(opened, where, hub)
    rs.advance_settle(where, ready, hub.ports())
    hub.runs = [hub.merge_run(conclusion="failure")]
    hub.pulls[900] = {"state": "open", "head": "c9"}
    got = rs.advance_settle(where, ready, hub.ports())
    body = read_plan(opened, pid).requests[got["request"]].body
    assert body["kind"] == ra.RELEASE_STUCK and "承認した HEAD" in body["reason"]


def test_5119_an_approval_the_cd_judges_lapsed_with_the_same_head_is_not_merged_again(opened, where):
    """HEAD が同じでも、CD と同じ判定で承認が有効でなければ同じ承認で実行し直さず、承認の取り直しとして止める（r1-8・r3-13）。
    判定は実行し直しの候補でだけ読む。"""
    pid = where["plan_id"]
    hub = _settle_hub()
    _first, ready, _sid = _answered(opened, where, hub)
    rs.advance_settle(where, ready, hub.ports())
    hub.runs = [hub.merge_run(status="in_progress", conclusion=None)]
    rs.advance_settle(where, ready, hub.ports())
    assert hub.lapse_calls == []
    hub.runs = [hub.merge_run(conclusion="failure")]
    hub.lapsed.add(900)
    got = rs.advance_settle(where, ready, hub.ports())
    body = read_plan(opened, pid).requests[got["request"]].body
    assert got["step"] == "stuck" and "承認が取り消された" in body["reason"] and len(_merges(hub)) == 1 and hub.lapse_calls == [900]


def test_5119_a_landed_release_whose_runs_keep_failing_is_stuck_without_asking_to_merge_again(opened, where, monkeypatch):
    pid = where["plan_id"]
    _limited(monkeypatch, 1)
    hub = _settle_hub()
    _first, ready, _sid = _answered(opened, where, hub)
    rs.advance_settle(where, ready, hub.ports())
    _land(hub)
    hub.runs = [hub.merge_run(conclusion="failure")]
    got = rs.advance_settle(where, ready, hub.ports())
    body = read_plan(opened, pid).requests[got["request"]].body
    assert body["landed"] == "landed" and "本番へは入った" in body["reason"] and "実行し直" not in body["reason"]


def test_5119_closing_the_stuck_after_a_failed_post_step_merges_again_instead_of_recording(opened, where, monkeypatch):
    """本番へ入った後の後処理の失敗で止まり、利用者が止まりを閉じても、後処理の成功を見ないまま記録へ進まない（r1-2・r2-2）。"""
    pid = where["plan_id"]
    _limited(monkeypatch, 1)
    hub = _settle_hub()
    first, ready, _sid = _answered(opened, where, hub)
    rs.advance_settle(where, ready, hub.ports())
    _land(hub)
    hub.runs = [hub.merge_run(conclusion="failure")]
    got = rs.advance_settle(where, ready, hub.ports())
    close_request(opened, pid, got["request"])
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "merge"
    assert read_plan(opened, pid).requests[first].release is None
    hub.runs = [hub.merge_run(run_id=31)]
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "record"


def test_5119_a_landed_release_whose_run_succeeded_waits_for_the_record_without_dispatching_or_stopping(opened, where, monkeypatch):
    """本番反映と後処理の成功を見た後は、記録の材料の未着だけで CD を実行し直さず、上限の試行でも止まりを開かない（r1-3・r1-4）。"""
    pid = where["plan_id"]
    _limited(monkeypatch, 1)
    hub = _settle_hub()
    first, ready, _sid = _answered(opened, where, hub)
    rs.advance_settle(where, ready, hub.ports())
    hub.pulls[900] = {"state": "merged", "head": "c1"}
    hub.runs = [hub.merge_run()]
    for _ in range(2):
        assert rs.advance_settle(where, ready, hub.ports())["step"] == "wait"
    view = read_plan(opened, pid)
    assert len(_merges(hub)) == 1 and not any(r.body.get("kind") == ra.RELEASE_STUCK for r in view.requests.values())
    _land(hub)
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "record"
    assert read_plan(opened, pid).requests[first].release["result"] == "released"


@pytest.mark.parametrize(("cause", "expected"), [("human", "stuck"), ("unknown", "stuck"), ("operational", "merge")])
def test_5119_a_merge_run_cancelled_by_a_person_is_not_dispatched_again(opened, where, cause, expected):
    """人か確かめられない主体が取り消した実行は実行し直さずに止め、運用上の停止だけを実行し直す（r1-6・r2-7）。閉じると再開する。"""
    pid = where["plan_id"]
    hub = _settle_hub()
    _first, ready, _sid = _answered(opened, where, hub)
    rs.advance_settle(where, ready, hub.ports())
    hub.runs = [hub.merge_run(conclusion="cancelled")]
    hub.cancel_causes[30] = cause
    got = rs.advance_settle(where, ready, hub.ports())
    assert got["step"] == expected and len(_merges(hub)) == (2 if expected == "merge" else 1)
    if expected == "stuck":
        body = read_plan(opened, pid).requests[got["request"]].body
        assert "取り消された" in body["reason"] and body["cancelled_run"] == 30
        # 知らせを閉じるだけでは起動し直さない。取り消された実行を指定して閉じたときだけ再開する（r3-5）
        close_request(opened, pid, got["request"])
        again = rs.advance_settle(where, ready, hub.ports())
        assert again["step"] == "stuck" and len(_merges(hub)) == 1
        with pytest.raises(model.Refused):
            close_request(opened, pid, again["request"], resume_run=31)
        close_request(opened, pid, again["request"], resume_run=30)
        assert rs.advance_settle(where, ready, hub.ports())["step"] == "merge"


def test_5119_a_pull_merged_outside_the_production_branch_is_not_landed(opened, where):
    """マージ済みでも、マージのコミットが本番ブランチから辿れなければ本番へ入ったとしない（r1-10）。開いていない PR は本番へ入らないので、
    待ち続けずに組み直しを案内して止める（PR 5319 の r1-5）。"""
    pid = where["plan_id"]
    hub = _settle_hub()
    first, ready, _sid = _answered(opened, where, hub)
    rs.advance_settle(where, ready, hub.ports())
    hub.pulls[900] = {"state": "merged", "head": "c1", "merge_commit": "m1"}
    hub.records[900] = {"version": "1.0.1", "release": 11}
    hub.runs = [hub.merge_run()]
    hub.off_production.add("m1")
    got = rs.advance_settle(where, ready, hub.ports())
    assert got["step"] == "stuck" and read_plan(opened, pid).requests[got["request"]].body["reason"] == rs.UNREACHABLE_PULL
    assert read_plan(opened, pid).requests[first].release is None


def test_5119_the_pull_and_the_queue_are_read_in_one_call(opened, where):
    """承認の対象の PR とキューに入っているかは同じ応答から読み、PR を読み直さない（r2-14・r3-8）。"""
    hub = _settle_hub()
    _first, ready, _sid = _answered(opened, where, hub)
    rs.advance_settle(where, ready, hub.ports())
    hub.runs = [hub.merge_run(conclusion="failure")]
    hub.pull_calls.clear()
    hub.queue_calls.clear()
    assert rs.advance_settle(where, ready, hub.ports())["step"] == "merge"
    assert hub.queue_calls == [900] and 900 not in hub.pull_calls


def test_5119_a_merge_dispatch_waits_while_the_request_is_locked(opened, where):
    """取り下げ（か回答の記録）が排他を持つ間は、マージを記録も起動もしない（r2-15）。"""
    pid = where["plan_id"]
    hub = _settle_hub()
    _first, ready, _sid = _answered(opened, where, hub)
    request = read_plan(opened, pid).requests[ready]
    with store.run_lock(opened, f"{pid}/request/{ready}"):
        got = rs._dispatch_merge(where, request, None, hub.ports())
    assert got["step"] == "wait" and _merges(hub) == [] and read_plan(opened, pid).requests[ready].dispatched is None
