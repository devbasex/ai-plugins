"""まとめたリリースの組み立ての、未マージのスプリントの PR を渡す起動（#5119）。

起動の前に PR を 1 回照会して、HEAD が動いたリクエストを出し直させ、main に入った PR を外して `prs` を載せる。
計画の記録は `test_plan_release_assemble` と同じ畳み込みの結果を直に作る。
"""

from __future__ import annotations

import pytest
from release_fakes import (
    OWN_RUN,
    FakeReleasePorts,
    place,
    read_plan,
)

from ndf.progress import lane, store
from ndf.progress.plan import RELEASE_KIND
from ndf.progress.plan import release_assemble as ra


def _req(key, kind, closed=None, **extra):
    body = {"kind": kind, **extra.pop("body", {})}
    return lane.Request(key, extra.pop("lane", None), body, "理由", closed=closed, **extra)


@pytest.fixture
def where(progress_url, root, opened):
    return place(progress_url, root, opened)


# --- #5119: 未マージのスプリントの PR を渡して組み立てる ---------------------------------------------------

H1, H2 = "1" * 40, "2" * 40


def _pr(state="open", head=H1):
    # マージ済みの PR は、本番ブランチの先頭から辿れる（`landed`）ものを既定にする
    return {"state": state, "head": head, **({"landed": True} if state == "merged" else {})}


def _bundled(st, pid, number, head=H1, lane_name="a"):
    """スプリントの PR `number` を HEAD `head` で保存した、リリースのリクエスト。"""
    body = {"kind": RELEASE_KIND, "lane": lane_name, "prs": [number], "heads": {str(number): head}}
    from ndf.progress import plan as _plan

    with store.transaction(st) as conn:
        return _plan.open_request(conn, pid, body, "理由", "organizer")


def _bundle_ports(**kw):
    from strategy_fixture import section

    from ndf.core.branch_strategy import Strategy

    return FakeReleasePorts(strategy=Strategy(section("plugin")), **kw)


def _unsupported(**merge):
    from strategy_fixture import section

    from ndf.core.branch_strategy import Strategy

    got = section("plugin")
    got["merge"].update(merge)
    return Strategy(got)


def _reqs(*pairs):
    return {k: _req(k, RELEASE_KIND, body=body) for k, body in pairs}


def _kinds(view, kind):
    return [r for r in view.requests.values() if r.body.get("kind") == kind]


def test_5119_bundle_of_splits_by_state_and_head():
    reqs = _reqs(
        ("a", {"prs": [1], "heads": {"1": H1}}),
        ("b", {"prs": [2], "heads": {"2": H1}}),
        ("c", {"prs": [3], "heads": {"3": H1}}),
        ("d", {"prs": [4]}),
        ("e", {"prs": [5], "heads": {"5": H1}}),
    )
    pulls = {1: _pr(), 2: _pr(head=H2), 3: _pr("merged", H2), 4: _pr(), 5: None}
    got = ra.bundle_of(reqs, ["a", "b", "c", "d", "e"], pulls)
    assert got.prs == (f"1@{H1}",)
    assert got.kept == ("a", "c")
    assert set(got.returned) == {"b", "d", "e"}
    assert f"#2 の HEAD が {H1} から {H2} へ動いた" == got.returned["b"]
    assert "HEAD を保存していない" in got.returned["d"]


def test_5119_bundle_of_leaves_prs_empty_when_every_pr_is_merged():
    reqs = _reqs(("a", {"prs": [1], "heads": {"1": H1}}), ("b", {"prs": [2]}))
    got = ra.bundle_of(reqs, ["a", "b"], {1: _pr("merged", H2), 2: _pr("merged", H2)})
    assert (got.prs, got.returned, got.kept) == ((), {}, ("a", "b"))


def test_5119_start_queries_the_prs_in_one_batch_and_sends_the_pinned_prs(opened, where):
    pid = where["plan_id"]
    first, second = _bundled(opened, pid, 10), _bundled(opened, pid, 11, lane_name="b")
    hub = _bundle_ports(pulls={10: _pr(), 11: _pr(head=H1)})
    assert ra.advance_assembly(where, [first, second], hub.ports())["step"] == "start"
    assert hub.pull_batches == [(10, 11)] and hub.pull_calls == []
    assert hub.dispatched[0]["prs"] == f"10@{H1} 11@{H1}"
    assert read_plan(opened, pid).assemblies[0]["prs"] == [f"10@{H1}", f"11@{H1}"]


def test_5119_a_merged_pr_not_in_production_returns_its_request_with_the_reason():
    reqs = _reqs(("a", {"prs": [1], "heads": {"1": H1}}), ("b", {"prs": [2], "heads": {"2": H1}}))
    got = ra.bundle_of(reqs, ["a", "b"], {1: {**_pr("merged", H2), "landed": False}, 2: _pr()})
    assert (got.prs, got.kept) == ((f"2@{H1}",), ("b",))
    assert "本番ブランチの先頭から辿れない" in got.returned["a"]


def test_5119_a_pr_already_in_main_is_not_sent(opened, where):
    pid = where["plan_id"]
    first, second = _bundled(opened, pid, 10), _bundled(opened, pid, 11, lane_name="b")
    hub = _bundle_ports(pulls={10: _pr("merged", H2), 11: _pr()})
    ra.advance_assembly(where, [first, second], hub.ports())
    assert hub.dispatched[0]["prs"] == f"11@{H1}"
    assert read_plan(opened, pid).assemblies[0]["batch"] == [first, second]


def test_5119_every_pr_in_main_is_assembled_as_before_without_prs(opened, where):
    pid = where["plan_id"]
    first = _bundled(opened, pid, 10)
    # 古い写しで `prs` を受けられなくても、すべて入っていれば起動できる（受け入れ条件 9）
    hub = FakeReleasePorts(pulls={10: _pr("merged", H2)}, inputs={"dispatch"})
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "start"
    assert hub.dispatched[0]["prs"] is None
    assert read_plan(opened, pid).assemblies[0]["prs"] == []


def test_5119_a_moved_pr_returns_its_request_without_stuck_and_the_rest_is_assembled(opened, where):
    pid = where["plan_id"]
    first, second = _bundled(opened, pid, 10), _bundled(opened, pid, 11, lane_name="b")
    hub = _bundle_ports(pulls={10: _pr(head=H2), 11: _pr()})
    assert ra.advance_assembly(where, [first, second], hub.ports())["step"] == "start"
    view = read_plan(opened, pid)
    assert view.requests[first].release["result"] == "returned"
    assert f"{H1} から {H2}" in view.requests[first].release["reason"]
    assert view.assemblies[0]["batch"] == [second]
    assert hub.dispatched[0]["prs"] == f"11@{H1}"
    assert not _kinds(view, ra.RELEASE_STUCK)


def test_5119_every_request_returned_writes_no_generation_and_dispatches_nothing(opened, where):
    pid = where["plan_id"]
    first = _bundled(opened, pid, 10)
    hub = _bundle_ports(pulls={10: _pr(head=H2)})
    got = ra.advance_assembly(where, [first], hub.ports())
    view = read_plan(opened, pid)
    assert got["returned"] == [first] and view.assemblies == () and hub.dispatched == []
    assert view.requests[first].release["result"] == "returned"
    assert ra.phase(view) == {"phase": "none", "batch": [], "ready": None}
    # 起動しないので、CD の実行の一覧も開いた PR も読まない
    assert hub.latest_calls == 0 and hub.calls == []


@pytest.mark.parametrize("blocked", ["setting", "workflow", "bump"])
def test_5119_a_blocked_rest_still_returns_the_moved_request_in_the_same_write(opened, where, blocked):
    pid = where["plan_id"]
    first, second = _bundled(opened, pid, 10), _bundled(opened, pid, 11, lane_name="b")
    pulls = {10: _pr(head=H2), 11: _pr()}
    if blocked == "setting":
        hub = FakeReleasePorts(pulls=pulls, strategy=_unsupported(commit="squash"))
    elif blocked == "workflow":
        hub = _bundle_ports(pulls=pulls, inputs={"step", "level"})
    else:
        hub = _bundle_ports(pulls=pulls, bump={"pr": 77, "branch": "release/v9.9.9", "head": "c9", "created_at": "t"})
    got = ra.advance_assembly(where, [first, second], hub.ports())
    view = read_plan(opened, pid)
    assert got["returned"] == [first] and view.requests[first].release["result"] == "returned"
    stuck = view.requests[got["request"]]
    assert stuck.body["kind"] == ra.RELEASE_STUCK and stuck.body["batch"] == [second]
    assert view.requests[second].release is None and hub.dispatched == []


@pytest.mark.parametrize("merge", [{"commit": "squash"}, {"commit": "rebase"}])
def test_5119_an_unsupported_setting_with_an_unmerged_pr_opens_stuck_and_sends_nothing(opened, where, merge):
    pid = where["plan_id"]
    first = _bundled(opened, pid, 10)
    hub = FakeReleasePorts(pulls={10: _pr()}, strategy=_unsupported(**merge))
    got = ra.advance_assembly(where, [first], hub.ports())
    stuck = read_plan(opened, pid).requests[got["request"]]
    assert stuck.body["kind"] == ra.RELEASE_STUCK and "先にマージ" in stuck.body["reason"]
    assert hub.dispatched == []


def test_5119_an_unsupported_setting_is_stopped_before_the_workflow_is_read(opened, where):
    """設定だけで組み立てられないと決まるときは、workflow の定義を読む前に止める（入力の不足より設定の理由を返す。r5-3）。"""
    pid = where["plan_id"]
    first = _bundled(opened, pid, 10)
    hub = FakeReleasePorts(pulls={10: _pr()}, strategy=_unsupported(commit="squash"), inputs={"step"})
    got = ra.advance_assembly(where, [first], hub.ports())
    stuck = read_plan(opened, pid).requests[got["request"]]
    assert "先にマージ" in stuck.body["reason"] and "dispatch" not in stuck.body["reason"]


def test_5119_a_workflow_without_the_dispatch_input_is_stopped_before_the_approval_is_asked(opened, where):
    """承認の後のマージの実行を起動に結び付ける入力 `dispatch` が無い workflow は、組み立ての前（承認を求める前）に止め、移行を案内する（r4-6）。"""
    pid = where["plan_id"]
    first = _bundled(opened, pid, 10)
    hub = FakeReleasePorts(pulls={10: _pr("merged", H2)}, inputs={"step", "level", "prs"})
    got = ra.advance_assembly(where, [first], hub.ports())
    stuck = read_plan(opened, pid).requests[got["request"]]
    assert (
        stuck.body["kind"] == ra.RELEASE_STUCK
        and "「入力 dispatch が無い写し」" in stuck.body["reason"]
        and ra.WORKFLOW_GUIDE in stuck.body["reason"]
    )
    assert hub.dispatched == [] and read_plan(opened, pid).assemblies == ()


def test_5119_a_workflow_without_the_prs_input_opens_stuck_with_the_guide(opened, where):
    pid = where["plan_id"]
    first = _bundled(opened, pid, 10)
    hub = _bundle_ports(pulls={10: _pr()}, inputs={"step", "level", "dispatch"})
    got = ra.advance_assembly(where, [first], hub.ports())
    stuck = read_plan(opened, pid).requests[got["request"]]
    assert stuck.body["kind"] == ra.RELEASE_STUCK and ra.WORKFLOW_GUIDE in stuck.body["reason"]
    assert hub.dispatched == [] and read_plan(opened, pid).assemblies == ()


def test_5119_all_missing_inputs_are_named_in_one_stop(opened, where):
    """入力 dispatch と prs が両方とも無ければ、1 回の止まりに両方を載せる（直して閉じた直後に残りで止まらない。r6-6）。"""
    pid = where["plan_id"]
    first = _bundled(opened, pid, 10)
    hub = _bundle_ports(pulls={10: _pr()}, inputs={"step", "level"})
    got = ra.advance_assembly(where, [first], hub.ports())
    reason = read_plan(opened, pid).requests[got["request"]].body["reason"]
    assert "「入力 dispatch が無い写し」「入力 prs が無い写し」" in reason and hub.dispatched == []


def _ended_without_pr(opened, where, hub, *batch):
    """開始と起動の後、実行が PR を作らずに終わったところまで進める。"""
    assert ra.advance_assembly(where, list(batch), hub.ports())["step"] == "start"
    hub.runs = [OWN_RUN]


def test_5119_runs_ended_without_a_pr_restart_with_the_requests_that_did_not_move(opened, where):
    pid = where["plan_id"]
    first, second = _bundled(opened, pid, 10), _bundled(opened, pid, 11, lane_name="b")
    hub = _bundle_ports(pulls={10: _pr(), 11: _pr()})
    _ended_without_pr(opened, where, hub, first, second)
    hub.pulls[10] = _pr(head=H2)
    got = ra.advance_assembly(where, [first, second], hub.ports())
    view = read_plan(opened, pid)
    assert got["step"] == "restart" and not _kinds(view, ra.RELEASE_STUCK)
    assert view.requests[first].release["result"] == "returned"
    assert [a["generation"] for a in view.assemblies] == [1, 2]
    assert (view.assemblies[1]["batch"], view.assemblies[1]["prs"]) == ([second], [f"11@{H1}"])
    assert hub.dispatched[-1]["prs"] == f"11@{H1}"


def test_5119_a_restart_with_nothing_left_writes_only_the_returned(opened, where):
    pid = where["plan_id"]
    first = _bundled(opened, pid, 10)
    hub = _bundle_ports(pulls={10: _pr()})
    _ended_without_pr(opened, where, hub, first)
    hub.pulls[10] = _pr(head=H2)
    latest = hub.latest_calls
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "restart"
    view = read_plan(opened, pid)
    assert len(view.assemblies) == 1 and len(hub.dispatched) == 1
    assert ra.phase(view)["phase"] == "none"
    assert hub.latest_calls == latest


def test_5119_a_restart_blocked_by_the_workflow_still_returns_the_moved_request(opened, where):
    pid = where["plan_id"]
    first, second = _bundled(opened, pid, 10), _bundled(opened, pid, 11, lane_name="b")
    hub = _bundle_ports(pulls={10: _pr(), 11: _pr()})
    _ended_without_pr(opened, where, hub, first, second)
    hub.pulls[10] = _pr(head=H2)
    hub.inputs = frozenset({"step", "level"})
    got = ra.advance_assembly(where, [first, second], hub.ports())
    view = read_plan(opened, pid)
    assert view.requests[first].release["result"] == "returned"
    assert view.requests[got["request"]].body["batch"] == [second] and len(hub.dispatched) == 1


@pytest.mark.parametrize("branch", ["release/bundle-11", "release/bundle-10-12"])
def test_5119_a_bundle_pr_whose_numbers_were_not_sent_is_not_taken_as_this_assembly(opened, where, branch):
    pid = where["plan_id"]
    first = _bundled(opened, pid, 10)
    hub = _bundle_ports(pulls={10: _pr()})
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "start"
    hub.bump = {"pr": 90, "branch": branch, "head": "c0", "created_at": OWN_RUN["created_at"]}
    hub.runs = [OWN_RUN]
    got = ra.advance_assembly(where, [first], hub.ports())
    stuck = read_plan(opened, pid).requests[got["request"]]
    assert stuck.body["kind"] == ra.RELEASE_STUCK and stuck.body["pr"] is None and stuck.body["branch"] is None
    assert not [c for c in hub.calls if c[0] == "start"]


def test_5119_a_bundle_pr_of_the_sent_prs_is_launched(opened, where):
    pid = where["plan_id"]
    first = _bundled(opened, pid, 10)
    hub = _bundle_ports(pulls={10: _pr()})
    ra.advance_assembly(where, [first], hub.ports())
    hub.bump = {"pr": 90, "branch": "release/bundle-10", "head": "c0", "created_at": "2000-01-01T00:01:00Z"}
    hub.runs = [OWN_RUN]
    hub.made = {OWN_RUN["id"]: [{"pr": 90, "branch": "release/bundle-10", "head": "c0"}]}
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "launch"


@pytest.mark.parametrize(
    "made",
    [
        [],
        [{"pr": 91, "branch": "release/bundle-10", "head": "c0"}],
        [{"pr": 90, "branch": "release/bundle-10", "head": "c9"}],
    ],
    ids=["no-notice", "other-pr", "other-head"],
)
def test_5119_a_users_bundle_pr_in_the_time_window_is_neither_taken_nor_closed(opened, where, made):
    """利用者が同じ書式で作ったまとめの PR は、成功した実行の時間帯に作られても、その実行の結果（注記）と番号・HEAD が
    一致しなければ自分の成果にしない。止まりは PR とブランチを持たないので、組み直しの片付けでも閉じず、ブランチを消さない（r1-7・r2-1・r2-2）。"""
    pid = where["plan_id"]
    first = _bundled(opened, pid, 10)
    hub = _bundle_ports(pulls={10: _pr()})
    ra.advance_assembly(where, [first], hub.ports())
    users = {"pr": 90, "branch": "release/bundle-10", "head": "c0", "created_at": "2000-01-01T00:01:00Z"}
    hub.bump, hub.runs, hub.made = dict(users), [OWN_RUN], {OWN_RUN["id"]: made}
    hub.pulls[90] = {"state": "open", "head": "c0"}
    hub.branches["release/bundle-10"] = "c0"
    got = ra.advance_assembly(where, [first], hub.ports())
    stuck = read_plan(opened, pid).requests[got["request"]]
    assert stuck.body["kind"] == ra.RELEASE_STUCK and stuck.body["pr"] is None and stuck.body["branch"] is None
    assert not [c for c in hub.calls if c[0] == "start"]
    # 止まりを閉じて組み直しても、利用者の PR を閉じず、ブランチも消さない
    from release_fakes import close_request

    close_request(opened, pid, got["request"])
    ra.advance_assembly(where, [first], hub.ports())
    assert not [c for c in hub.calls if c[0] in ("close", "delete")]
    assert hub.pulls[90]["state"] == "open" and hub.branches["release/bundle-10"] == "c0"


def test_5119_runs_ended_without_a_pr_and_nothing_moved_still_open_stuck(opened, where):
    pid = where["plan_id"]
    first = _bundled(opened, pid, 10)
    hub = _bundle_ports(pulls={10: _pr()})
    _ended_without_pr(opened, where, hub, first)
    got = ra.advance_assembly(where, [first], hub.ports())
    assert read_plan(opened, pid).requests[got["request"]].body["kind"] == ra.RELEASE_STUCK


def test_5119_an_unstarted_generation_written_before_prs_existed_is_regenerated(opened, where):
    from ndf.progress import model, plan as _plan

    pid = where["plan_id"]
    first = _bundled(opened, pid, 10)
    with store.transaction(opened) as conn:
        old = {"generation": 1, "batch": [first], "level": "", "after": 7}
        _plan._append(conn, pid, [model.EventDraft("release_assembly_started", "workflow", "1", payload=old)])
    hub = _bundle_ports(pulls={10: _pr()})
    assert ra.advance_assembly(where, [first], hub.ports())["step"] == "restart"
    view = read_plan(opened, pid)
    assert "prs" not in view.assemblies[0]
    assert view.assemblies[-1]["generation"] == 2 and view.assemblies[-1]["prs"] == [f"10@{H1}"]
    assert hub.dispatched[0]["prs"] == f"10@{H1}"


def test_5119_reassembling_from_a_generation_that_is_no_longer_the_latest_writes_nothing(opened, where):
    pid = where["plan_id"]
    first = _bundled(opened, pid, 10)
    hub = _bundle_ports(pulls={10: _pr()})
    ra.advance_assembly(where, [first], hub.ports())
    started = read_plan(opened, pid).assemblies[-1]
    stale = {**started, "generation": 9}
    got = ra._reassemble(where, stale, ra.Bundle((), {first: "動いた"}, ()), hub.ports())
    view = read_plan(opened, pid)
    assert got["stale"] is True and view.requests[first].release is None and len(view.assemblies) == 1
