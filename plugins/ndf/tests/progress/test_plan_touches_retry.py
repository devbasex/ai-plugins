"""触る場所の観測が書く `touches_retry` の下書きの中身（#4295）。DB への追記は差し替えて、下書きをそのまま確かめる。"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from ndf.progress import lane
from ndf.progress.plan import touches


@pytest.fixture
def written(monkeypatch):
    """`_record` に渡った下書きを (種類, レーン, 中身) で集める。"""
    drafts: list = []
    monkeypatch.setattr(touches, "_record", lambda _ctx, got: drafts.extend((d.kind, d.row_key, d.payload) for d in got))
    return drafts


def _ctx(retries=None, **more):
    view = SimpleNamespace(retries=retries or {}, touches={})
    ctx = touches.Cycle(spec={}, memory=touches.Memory(), deadline=0.0, view=view)
    for name, value in more.items():
        setattr(ctx, name, value)
    return ctx


def _unknown_design(reason, number):
    return {"row": "r1", "source": "design", "design_pr": number, "files": None, "from": [], "reason": reason}


def _unknown_final(reason):
    return {"row": "r1", "source": "diff", "files": None, "from": [], "pulls": [], "final": True, "reason": reason}


@pytest.mark.parametrize("number", [7, None])
def test_a_design_failure_writes_the_count_with_the_design_pr(written, number):
    target = SimpleNamespace(key=("a", "r1"))
    touches._design_failed(_ctx(), target, number, 0, "読めない")
    retry = {"row": "r1", "source": "design", "design_pr": number, "failures": 1, "reason": "読めない"}
    assert written == [(lane.TOUCHES_RETRY, "a", retry)]


def test_a_design_failure_at_the_limit_also_writes_unknown_files(written):
    touches._design_failed(_ctx(), SimpleNamespace(key=("a", "r1")), 7, 2, "読めない")
    retry = {"row": "r1", "source": "design", "design_pr": 7, "failures": 3, "reason": "読めない"}
    assert written == [(lane.TOUCHES_RETRY, "a", retry), (lane.TOUCHES_FOUND, "a", _unknown_design("読めない", 7))]


def _closing(retries, scan_failed=None, file_failed=False, complete=True, listed=False):
    target = SimpleNamespace(key=("a", "r1"), repo="o/r")
    scan = SimpleNamespace(failed=scan_failed, complete=complete, listed=listed, since=datetime.now(UTC) if listed else None)
    final, drafts = touches._closing(_ctx(retries), target, scan, file_failed)
    return final, [(d.kind, d.row_key, d.payload) for d in drafts]


def _diff_retry(count, reason):
    return (lane.TOUCHES_RETRY, "a", {"row": "r1", "source": "diff", "failures": count, "reason": reason})


@pytest.mark.parametrize(
    ("given", "reason"),
    [
        ({"scan_failed": "down", "file_failed": True}, "down"),
        ({"file_failed": True}, "変えたファイルを読めない"),
        ({}, touches.STALLED_REASON),
    ],
)
def test_a_closing_failure_writes_the_count_without_a_design_pr(given, reason):
    assert _closing({}, **given) == (False, [_diff_retry(1, reason)])


def test_a_closing_failure_at_the_limit_also_writes_the_unknown_final():
    final, drafts = _closing({("a", "r1", "diff"): (2, None)}, scan_failed="down")
    assert not final
    assert drafts == [_diff_retry(3, "down"), (lane.TOUCHES_FOUND, "a", _unknown_final("down（o/r。読み残し: 無し）"))]


def test_a_closing_success_after_a_failure_writes_zero_with_the_text_none():
    assert _closing({("a", "r1", "diff"): (1, None)}, complete=False, listed=True) == (False, [_diff_retry(0, "None")])
    assert _closing({}, complete=False, listed=True) == (False, [])
    assert _closing({("a", "r1", "diff"): (1, None)}, complete=False) == (False, [])


def _unreadable(state, holding=False):
    return ("a", SimpleNamespace(key="r1", state=state, holding=holding), "読めない")


def test_an_unreadable_ended_row_counts_on_the_diff_and_ends_at_the_limit(written):
    ctx = _ctx(unreadable=[_unreadable("completed")])
    touches._count_unreadable(ctx)
    assert written == [_diff_retry(1, "読めない")] and not ctx.final_written
    written.clear()
    ctx = _ctx({("a", "r1", "diff"): (2, None)}, unreadable=[_unreadable("completed")])
    touches._count_unreadable(ctx)
    assert written == [_diff_retry(3, "読めない"), (lane.TOUCHES_FOUND, "a", _unknown_final("読めない"))] and ctx.final_written


def test_an_unreadable_waiting_row_counts_on_the_design_without_a_design_pr_up_to_the_limit(written, monkeypatch):
    monkeypatch.setattr(lane, "touches_wait", lambda *_a: ["touches_design"])
    for failures in (0, 2, 3):
        ctx = _ctx({("a", "r1", "design"): (failures, 7)}, unreadable=[_unreadable(lane.RUNNING, holding=True)])
        touches._count_unreadable(ctx)
        assert not ctx.final_written
    assert written == [
        (lane.TOUCHES_RETRY, "a", {"row": "r1", "source": "design", "failures": count, "reason": "読めない"}) for count in (1, 3)
    ]
