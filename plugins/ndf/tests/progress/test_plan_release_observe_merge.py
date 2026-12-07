"""承認の後のマージの観測（`release_settle._observe_merge`）の振る舞い（I-004 で CD の実行と取り消しの観測を分ける前に固定した）。

固定するのは、返す `_Observed` の各値と、どの外の口をどの条件で読むか（読まない口は呼ばれたら落とす）。
"""

from __future__ import annotations

from typing import Any, Optional

import pytest

from ndf.core.release_approval import OPERATIONAL
from ndf.progress import lane
from ndf.progress.lane.types import RESUMED, RESUMED_RUN
from ndf.progress.plan import release_settle as rs
from ndf.progress.plan import release_shared as shared

PR = 7
IDENT = "abc"
AT = "2026-12-06T00:00:00Z"


def _title(pr: int = PR, ident: str = IDENT) -> str:
    return f"ndf merge pr={pr} approval=1 dispatch={ident}"


def _run(rid: int, conclusion: Optional[str] = shared.RUN_SUCCESS, status: str = shared.RUN_COMPLETED, title: Optional[str] = None) -> dict:
    return {
        "id": rid,
        "status": status,
        "conclusion": conclusion,
        "display_title": _title() if title is None else title,
        "html_url": f"https://example.invalid/runs/{rid}",
    }


class _Ports:
    """`_observe_merge` が読む口だけを持つ差し替え。呼んだ口と引数を `calls` に残す。値を与えない口は呼ばれたら落とす。"""

    def __init__(self, **values: Any) -> None:
        self.values = values
        self.calls: list[tuple[str, Any]] = []

    def _get(self, name: str, arg: Any) -> Any:
        self.calls.append((name, arg))
        if name not in self.values:
            raise AssertionError(f"読まないはずの口 {name}({arg!r}) を呼んだ")
        got = self.values[name]
        return got(arg) if callable(got) else got

    def overdue(self, at: str) -> bool:
        return self._get("overdue", at)

    def cd_runs(self, after: int) -> list:
        return self._get("cd_runs", after)

    def cancel_cause(self, run: int) -> str:
        return self._get("cancel_cause", run)

    def queued_pull(self, number: int) -> Optional[dict]:
        return self._get("queued_pull", number)

    def dequeued_after(self, number: int, at: str) -> bool:
        return self._get("dequeued_after", (number, at))

    def on_production(self, commit: str) -> bool:
        return self._get("on_production", commit)

    def squash_landed(self, number: int) -> bool:
        return self._get("squash_landed", number)

    def names(self) -> list[str]:
        return [n for n, _ in self.calls]


def _ready(dispatched: Optional[dict] = None) -> lane.Request:
    return lane.Request(key="r1", lane=None, body={"pr": PR, "batch": ["a"]}, reason=None, dispatched=dispatched)


def _dispatched(**extra: Any) -> dict:
    return {"at": AT, "after": 100, "dispatch": IDENT, **extra}


def _legacy(**extra: Any) -> dict:
    return {"at": AT, "after": 100, **extra}


def _open(queued: bool = False) -> dict:
    return {"state": shared.PR_OPEN, "head": "h1", "queued": queued}


def test_i004_without_dispatch_reads_only_the_pull_and_leaves_the_landing_unknown():
    ports = _Ports(queued_pull=_open())
    got = rs._observe_merge(_ready(), ports)
    assert got == rs._Observed(rs.Linked(None, None, False), {**_open(), "landing_commit": None}, False, None, rs.UNKNOWN)
    assert ports.names() == ["queued_pull"]


def test_i004_a_successful_linked_run_with_the_pull_left_open_is_not_landed_after_reading_the_dequeue():
    ports = _Ports(overdue=False, cd_runs=[_run(101)], queued_pull=_open(), dequeued_after=False)
    got = rs._observe_merge(_ready(_dispatched()), ports)
    assert got.linked == rs.Linked(rs.DONE, "https://example.invalid/runs/101", True, None)
    assert (got.dequeued, got.cancelled, got.landed, got.unreachable) == (False, None, rs.NOT_LANDED, False)
    assert ports.calls[:3] == [("overdue", AT), ("cd_runs", 100), ("queued_pull", PR)]
    assert ("dequeued_after", (PR, AT)) in ports.calls


def test_i004_a_dequeue_after_the_dispatch_is_returned():
    ports = _Ports(overdue=False, cd_runs=[_run(101)], queued_pull=_open(), dequeued_after=True)
    got = rs._observe_merge(_ready(_dispatched()), ports)
    assert (got.dequeued, got.landed) == (True, rs.NOT_LANDED)


def test_i004_a_run_cancelled_by_a_person_is_returned_as_cancelled():
    ports = _Ports(
        overdue=False,
        cd_runs=[_run(101), _run(102, rs.RUN_CANCELLED)],
        cancel_cause="person",
        queued_pull=_open(),
        dequeued_after=False,
    )
    got = rs._observe_merge(_ready(_dispatched()), ports)
    assert got.linked == rs.Linked(rs.DONE, "https://example.invalid/runs/102", False, 102)
    assert got.cancelled == 102
    assert ("cancel_cause", 102) in ports.calls


def test_i004_an_operational_cancel_is_not_returned_as_cancelled():
    ports = _Ports(
        overdue=False, cd_runs=[_run(102, rs.RUN_CANCELLED)], cancel_cause=OPERATIONAL, queued_pull=_open(), dequeued_after=False
    )
    got = rs._observe_merge(_ready(_dispatched()), ports)
    assert got.linked.cancelled == 102
    assert got.cancelled is None


def test_i004_a_cancel_resumed_by_its_run_id_is_not_cancelled_and_the_cause_is_not_read():
    ports = _Ports(overdue=False, cd_runs=[_run(102, rs.RUN_CANCELLED)], queued_pull=_open(), dequeued_after=False)
    got = rs._observe_merge(_ready(_dispatched(**{RESUMED_RUN: 102})), ports)
    assert got.cancelled is None
    assert "cancel_cause" not in ports.names()


def test_i004_a_running_linked_run_reads_neither_the_queue_flag_nor_the_dequeue():
    ports = _Ports(overdue=False, cd_runs=[_run(101, None, status="in_progress")], queued_pull=_open())
    got = rs._observe_merge(_ready(_dispatched()), ports)
    assert got.linked == rs.Linked(rs.RUNNING, "https://example.invalid/runs/101", False)
    assert (got.dequeued, got.cancelled, got.landed) == (False, None, rs.UNKNOWN)
    assert "dequeued_after" not in ports.names()


@pytest.mark.parametrize("overdue, state", [(False, rs.RUNNING), (True, rs.UNSENT)])
def test_i004_no_linked_run_waits_until_overdue_then_is_unsent(overdue, state):
    other = _run(101, title=_title(pr=8))
    ports = _Ports(overdue=overdue, cd_runs=[other], queued_pull=_open(), dequeued_after=False)
    got = rs._observe_merge(_ready(_dispatched()), ports)
    assert got.linked == rs.Linked(state, None, False)
    assert got.landed == (rs.NOT_LANDED if state == rs.UNSENT else rs.UNKNOWN)


def test_i004_a_queued_pull_is_unknown_without_reading_the_dequeue():
    ports = _Ports(overdue=False, cd_runs=[_run(101)], queued_pull=_open(queued=True))
    got = rs._observe_merge(_ready(_dispatched()), ports)
    assert (got.dequeued, got.landed) == (False, rs.UNKNOWN)
    assert "dequeued_after" not in ports.names()


def test_i004_a_resumed_dispatch_does_not_read_the_dequeue():
    ports = _Ports(overdue=False, cd_runs=[_run(101)], queued_pull=_open())
    got = rs._observe_merge(_ready(_dispatched(**{RESUMED: True})), ports)
    assert (got.dequeued, got.landed) == (False, rs.NOT_LANDED)
    assert "dequeued_after" not in ports.names()


def test_i004_a_legacy_dispatch_is_unlinked_and_stopped_without_reading_runs_or_the_dequeue():
    ports = _Ports(overdue=True, queued_pull=_open())
    got = rs._observe_merge(_ready(_legacy()), ports)
    assert got.linked == rs.Linked(rs.UNLINKED, None, False, rs.UNKNOWN_RUN)
    assert (got.cancelled, got.dequeued, got.landed, got.unreachable) == (rs.UNKNOWN_RUN, False, rs.NOT_LANDED, False)
    assert "cd_runs" not in ports.names()
    assert "dequeued_after" not in ports.names()
    assert "cancel_cause" not in ports.names()


def test_i004_a_resumed_legacy_dispatch_does_not_read_runs_before_overdue():
    ports = _Ports(overdue=False, queued_pull=_open())
    got = rs._observe_merge(_ready(_legacy(**{RESUMED_RUN: rs.UNKNOWN_RUN})), ports)
    assert got.linked == rs.Linked(rs.RUNNING, None, False)
    assert got.cancelled is None
    assert "cd_runs" not in ports.names()


@pytest.mark.parametrize("status, state", [("in_progress", rs.RUNNING), (shared.RUN_COMPLETED, rs.UNSENT)])
def test_i004_a_resumed_legacy_dispatch_reads_runs_after_overdue(status, state):
    ports = _Ports(overdue=True, cd_runs=[_run(101, None, status=status, title="build")], queued_pull=_open(), dequeued_after=False)
    got = rs._observe_merge(_ready(_legacy(**{RESUMED_RUN: rs.UNKNOWN_RUN})), ports)
    assert got.linked == rs.Linked(state, None, False)
    assert got.cancelled is None
    assert ("cd_runs", 100) in ports.calls


def test_i004_a_legacy_dispatch_whose_pull_closed_without_landing_is_unreachable_and_not_cancelled():
    closed = {"state": shared.PR_CLOSED, "head": "h1", "queued": False}
    ports = _Ports(overdue=True, queued_pull=closed, squash_landed=False)
    got = rs._observe_merge(_ready(_legacy()), ports)
    assert got.unreachable is True
    assert got.cancelled is None
    assert got.landed == rs.NOT_LANDED
    assert got.linked.state == rs.UNLINKED


def test_pr_5319_a_pull_closed_before_the_first_dispatch_is_unreachable():
    """r1-5: 承認の記録の後、初回の起動より前に人が閉じた PR は、起動の記録が無くても待たずに止める（`unreachable`）。"""
    closed = {"state": shared.PR_CLOSED, "head": "h1", "queued": False}
    got = rs._observe_merge(_ready(None), _Ports(queued_pull=closed, squash_landed=False))
    assert (got.unreachable, got.landed, got.cancelled) == (True, rs.NOT_LANDED, None)


def test_pr_5319_a_pull_merged_outside_production_after_an_identified_dispatch_is_unreachable():
    """r1-5: 識別子のある起動の後に、本番の外へマージされた PR は、実行が終わっても `unknown` のまま待たずに止める。"""
    merged = {"state": shared.PR_MERGED, "head": "h1", "merge_commit": "m1", "queued": False}
    ports = _Ports(overdue=False, cd_runs=[_run(101)], queued_pull=merged, on_production=False)
    got = rs._observe_merge(_ready(_dispatched()), ports)
    assert (got.unreachable, got.landed) == (True, rs.UNKNOWN)


def test_i004_a_merged_pull_on_production_is_landed():
    merged = {"state": shared.PR_MERGED, "head": "h1", "merge_commit": "m1", "queued": False}
    ports = _Ports(overdue=False, cd_runs=[_run(101)], queued_pull=merged, on_production=True)
    got = rs._observe_merge(_ready(_dispatched()), ports)
    assert got.pull == {**merged, "landing_commit": "m1"}
    assert (got.landed, got.unreachable, got.dequeued) == (rs.LANDED, False, False)
    assert ("on_production", "m1") in ports.calls


def test_i004_runs_are_read_before_the_pull():
    ports = _Ports(overdue=False, cd_runs=[_run(101)], queued_pull=_open(), dequeued_after=False)
    rs._observe_merge(_ready(_dispatched()), ports)
    names = ports.names()
    assert names.index("cd_runs") < names.index("queued_pull")
