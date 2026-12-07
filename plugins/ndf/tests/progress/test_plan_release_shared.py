"""組み立て（`release_assemble`）と承認の後（`release_settle`）が共有する部品（`release_shared`）の振る舞い（I-001 で移す前に固定した）。

共有する部品: 外を呼ぶ口（`Ports`・`PortError`）・定数・リクエストの本文の値と PR の番号・固定の書式「番号@SHA」・知らせを開いた結果・計画の接続と読み出し・出し直しの記録（`return_requests`）・片付け（`cleanup_bump`）。
"""

from __future__ import annotations

import pytest
from release_fakes import RECORD, FakeReleasePorts, place, read_plan, release_request, sprint_lane

from ndf.progress import lane, model, store
from ndf.progress.lane.types import DISPATCH_ASSEMBLE
from ndf.progress.plan import RELEASE_KIND
from ndf.progress.plan import release_assemble as ra
from ndf.progress.plan import release_shared as shared
from ndf.progress.plan import release_settle


def _req(body, key="r1"):
    return lane.Request(key, None, body, "理由")


# --- 定数と外を呼ぶ口 -----------------------------------------------------------------------------------------


def test_i001_shared_constants_keep_their_values():
    """CD の workflow の入力・GitHub の語・計画の記録の語と一致する値なので、移しても変えない。"""
    assert (shared.PR_OPEN, shared.PR_MERGED, shared.PR_CLOSED) == ("open", "merged", "closed")
    assert (shared.RUN_COMPLETED, shared.RUN_SUCCESS, release_settle.RUN_CANCELLED) == ("completed", "success", "cancelled")
    assert (shared.CLEANUP, shared.ASSEMBLE, shared.MERGE, shared.SETTLE) == ("cleanup", DISPATCH_ASSEMBLE, "merge", "settle")
    assert (shared.RELEASE_LEFTOVER, shared.RELEASE_WAITING, ra.DISPATCHED) == ("release_leftover", "release_waiting", "dispatched")
    assert (shared.APPROVED, shared.REJECTED) == ("approved", "rejected")
    assert shared.ACTOR == model.WORKFLOW_ACTOR
    assert shared.TEMPLATE == "lanes-release"


def test_i001_port_error_is_an_exception_and_ports_has_every_call_the_fake_fills():
    assert issubclass(shared.PortError, Exception)
    with pytest.raises(shared.PortError, match="打てない"):
        raise shared.PortError("打てない")
    ports = FakeReleasePorts().ports()
    assert isinstance(ports, shared.Ports)
    assert all(callable(getattr(ports, name)) for name in shared.Ports._fields)


def test_i001_settle_reads_the_same_shared_parts_as_assembly():
    """承認の後は組み立てと同じ口・定数を使う（別の値を持たない）。"""
    assert release_settle.shared is shared
    assert (ra.Ports, ra.PortError, ra.cleanup_bump, ra.ACTOR) == (shared.Ports, shared.PortError, shared.cleanup_bump, shared.ACTOR)


# --- リクエストの本文の値と PR の番号 ---------------------------------------------------------------------------


@pytest.mark.parametrize(("body", "want"), [({}, []), ({"prs": None}, []), ({"prs": [1]}, [1])])
def test_i001_valued_falls_back_to_empty_on_a_missing_or_none_value(body, want):
    assert shared.valued(body, "prs", []) == want


def test_i001_numbers_of_joins_prs_and_head_keys_sorted_without_duplicates():
    request = _req({"prs": [12, "3"], "heads": {"12": "h12", "7": "h7"}})
    assert shared.numbers_of(request) == [3, 7, 12]
    assert shared.numbers_of(_req({"prs": None, "heads": None})) == []


def test_i001_numbers_of_all_collects_the_numbers_of_the_given_keys_only():
    requests = {"a": _req({"prs": [5, 2]}, "a"), "b": _req({"heads": {"2": "h", "9": "h"}}, "b"), "c": _req({"prs": [100]}, "c")}
    assert shared.numbers_of_all(requests, ["a", "b"]) == [2, 5, 9]
    assert shared.numbers_of_all(requests, []) == []


def test_i001_pin_format_round_trips_and_head_moved_reason_names_both_heads():
    assert shared.pin_of(42, "abc") == "42@abc"
    assert shared.pinned_number(shared.pin_of(42, "abc")) == 42
    assert shared.head_moved_reason(42, "h1", "h2") == "#42 の HEAD が h1 から h2 へ動いた"
    assert shared.head_moved_reason(42, "h1", None) == "#42 の HEAD が h1 から None へ動いた"


# --- マージの起動の識別子（承認の後と組み立てが持つ） ---------------------------------------------------------------------------------------


def test_i001_dispatch_id_reads_the_identifier_as_text_or_none():
    assert release_settle.dispatch_id({"dispatch": 5}) == "5"
    assert release_settle.dispatch_id({"dispatch": None}) is None
    assert release_settle.dispatch_id({}) is None


def test_i001_with_dispatch_adds_the_identifier_to_a_copy():
    body = {"step": "merge", "pr": 900}
    got = release_settle.with_dispatch(body, "d1")
    assert got == {"step": "merge", "pr": 900, "dispatch": "d1"}
    assert body == {"step": "merge", "pr": 900}
    assert release_settle.dispatch_id(got) == "d1"


@pytest.mark.parametrize(("inputs", "want"), [(frozenset({"step", "dispatch"}), True), (frozenset({"step", "pr"}), False)])
def test_i001_takes_dispatch_checks_the_workflow_inputs(inputs, want):
    assert ra.takes_dispatch(inputs) is want


# --- 知らせを開いた結果 ---------------------------------------------------------------------------------------


def test_i001_told_returns_the_opened_request_or_a_stale_result():
    assert shared.told("waiting", "k1", release_settle.SETTLE_MOVED) == {"ok": True, "step": "waiting", "request": "k1"}
    assert shared.told("waiting", None, release_settle.SETTLE_MOVED) == {"ok": False, "stale": True, "detail": release_settle.SETTLE_MOVED}
    assert shared.moved_on("変わった") == {"ok": False, "stale": True, "detail": "変わった"}
    assert release_settle.SETTLE_MOVED == "観測の後にまとめたリリースの進みが変わった"


# --- 計画の接続と読み出し ---------------------------------------------------------------------------------------


@pytest.fixture
def where(progress_url, root, opened):
    return place(progress_url, root, opened)


def test_i001_plan_view_and_plan_conn_read_the_plan_of_the_spec(opened, where):
    pid = where["plan_id"]
    key = release_request(opened, pid)
    view = shared.plan_view(where)
    assert view.requests[key].body["kind"] == RELEASE_KIND
    with shared.plan_conn(where) as conn:
        assert lane.read_plan(conn, pid)[0].requests.keys() == view.requests.keys()


# --- 出し直しの記録 -------------------------------------------------------------------------------------------


def test_i001_return_requests_records_returned_once_and_answers_the_lane_row(opened, where):
    pid = where["plan_id"]
    key, _sid = sprint_lane(opened, pid)
    with store.transaction(opened) as conn:
        view, rows = lane.read_view(conn, pid)
        shared.return_requests(conn, pid, view, rows, {key: "HEAD が動いた"})
    after = read_plan(opened, pid)
    assert after.requests[key].release == {"result": "returned", "reason": "HEAD が動いた", "batch": [key]}
    with store.transaction(opened) as conn:
        _view, rows = lane.read_view(conn, pid)
        answered = rows["a"][0].answered_seq
    assert answered is not None
    # 結果のあるリクエストには重ねて書かない
    with store.transaction(opened) as conn:
        view, rows = lane.read_view(conn, pid)
        shared.return_requests(conn, pid, view, rows, {key: "別の理由"})
    assert read_plan(opened, pid).requests[key].release["reason"] == "HEAD が動いた"
    with store.transaction(opened) as conn:
        assert lane.read_view(conn, pid)[1]["a"][0].answered_seq == answered


# --- 片付け（既存の test_plan_release_assemble に無い分岐） ------------------------------------------------------


def test_i001_cleanup_bump_without_a_branch_record_is_settled_after_closing_the_open_pr():
    hub = FakeReleasePorts(pulls={900: {"state": "open", "head": "c1"}})
    assert shared.cleanup_bump({"pr": 900}, hub.ports()) == (True, "削除するブランチの記録が無い")
    assert hub.calls == [("close", 900)]


def test_i001_cleanup_bump_without_a_pr_record_deletes_the_branch_only():
    hub = FakeReleasePorts(branches={"release/v1.0.1": "c1"})
    done, reason = shared.cleanup_bump({"branch": "release/v1.0.1", "recorded_head": "c1"}, hub.ports())
    assert (done, reason) == (True, "ブランチ release/v1.0.1 を削除した")
    assert hub.calls == [("delete", "release/v1.0.1", "c1")]


def test_i001_cleanup_bump_reasons_for_a_merged_pr_and_a_missing_branch():
    merged = FakeReleasePorts(pulls={900: {"state": "merged", "head": "c1"}})
    assert shared.cleanup_bump(RECORD, merged.ports()) == (True, "版上げの PR #900 はマージ済みで、ブランチを削除しない")
    gone = FakeReleasePorts(pulls={900: {"state": "closed", "head": "c1"}})
    assert shared.cleanup_bump(RECORD, gone.ports()) == (True, "ブランチ release/v1.0.1 は既に無い")
    refused = FakeReleasePorts(pulls={900: {"state": "closed", "head": "c1"}}, branches={"release/v1.0.1": "c1"}, refuse_delete=True)
    done, reason = shared.cleanup_bump(RECORD, refused.ports())
    assert done is False and reason.startswith("ブランチ release/v1.0.1 を削除できない: ")
