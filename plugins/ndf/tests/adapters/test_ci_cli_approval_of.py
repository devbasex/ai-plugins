"""`ci_cli._approval_of` の照らし合わせの順序（I-009 の書き換えの前に今の振る舞いを固定する）。

提示に結び付いたマージの照らし合わせ（`ci_plan.bound_check`）が止めればそれを返し、CD の照らし合わせ（`trail.cd_mvv_stale`）と
証跡の判定（`_approved_by`）を打たない。通れば CD の扱う PR で古い MVV 判定を `approval_stale` にし、どちらも通れば `_approved_by`
の値を返す。コメントの一覧は必要なときだけ 1 回読み、3 つの判定へ同じ一覧を渡して、呼び手にも返す（#4990）。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Optional

import pytest

from ndf import ci_cli
from ndf.core import merge_approval, production_merge
from ndf.core.production_merge import Verdict

TARGET = merge_approval.MergeTarget("o/r", 7, "main", "a" * 40)
SEEN = ["comment"]
CD_NOW = object()


class _Hub:
    def __init__(self) -> None:
        self.read: list[int] = []

    def comments(self, number: int) -> list[Any]:
        self.read.append(number)
        return SEEN


class _Calls:
    def __init__(self) -> None:
        self.bound_check: list[Any] = []
        self.cd_now: int = 0
        self.cd_stale: list[Any] = []
        self.approved_by: list[Any] = []


def _args(approval: Optional[str] = None, config: Optional[str] = None, gate: str = production_merge.STALE) -> SimpleNamespace:
    return SimpleNamespace(presentation="p" if approval else None, approval=approval, approved_config=config, production_gate=gate)


def _pull() -> SimpleNamespace:
    return SimpleNamespace(number=7, head_sha="a" * 40, base_ref="main")


def _pair(oid: str = "c1") -> SimpleNamespace:
    return SimpleNamespace(base=SimpleNamespace(oid=oid))


def _wire(
    monkeypatch: pytest.MonkeyPatch,
    *,
    cd: bool,
    bound_stop: Optional[dict] = None,
    old: Optional[str] = None,
    approved: tuple[Optional[str], Optional[dict]] = ("octocat", None),
) -> _Calls:
    calls = _Calls()

    def bound_check(args, hub, pull, target, pair, seen):
        calls.bound_check.append(seen)
        return bound_stop

    def cd_now(hub, pull, pair):
        calls.cd_now += 1
        return CD_NOW if cd else None

    def cd_mvv_stale(hub, pull, now, seen):
        calls.cd_stale.append((now, seen))
        return SimpleNamespace(detail=old) if old is not None else None

    def approved_by(args, hub, pull, target, verdict, read):
        calls.approved_by.append(read.seen)
        return approved

    monkeypatch.setattr(ci_cli.ci_plan, "bound_check", bound_check)
    monkeypatch.setattr(ci_cli.trail, "cd_now", cd_now)
    monkeypatch.setattr(ci_cli.trail, "cd_mvv_stale", cd_mvv_stale)
    monkeypatch.setattr(ci_cli, "_approved_by", approved_by)
    return calls


def _call(args: SimpleNamespace, hub: _Hub, pair: Any = None):
    return ci_cli._approval_of(args, hub, ci_cli._Reading(_pull(), TARGET, pair or _pair()), Verdict.AUTOMATIC)


def test_a_bound_stop_is_returned_without_the_cd_check_or_the_trail(monkeypatch) -> None:
    stop = {"kind": "bound"}
    calls = _wire(monkeypatch, cd=True, bound_stop=stop, old="古い")
    hub = _Hub()
    approved_by, bound, stopped, seen = _call(_args("q1", "c1"), hub)
    assert (approved_by, stopped, seen) == (None, stop, SEEN)
    assert bound is not None and bound.approval == "q1"
    assert calls.cd_stale == [] and calls.approved_by == []
    assert hub.read == [7]


def test_an_old_mvv_of_a_cd_pull_stops_as_stale_with_the_pull_number(monkeypatch) -> None:
    calls = _wire(monkeypatch, cd=True, old="古い MVV 判定")
    hub = _Hub()
    approved_by, bound, stopped, _ = _call(_args(), hub)
    assert approved_by is None and bound is None
    assert stopped is not None and stopped == ci_cli._stale(TARGET, "#7 の古い MVV 判定")
    assert calls.cd_stale == [(CD_NOW, SEEN)] and calls.approved_by == []
    assert calls.bound_check == [SEEN]


def test_passing_both_checks_returns_the_trail_with_the_same_comments(monkeypatch) -> None:
    unapproved = {"kind": "gate"}
    calls = _wire(monkeypatch, cd=True, approved=(None, unapproved))
    hub = _Hub()
    assert _call(_args(), hub) == (None, None, unapproved, SEEN)
    assert calls.bound_check == [SEEN] and calls.cd_stale == [(CD_NOW, SEEN)] and calls.approved_by == [SEEN]
    assert hub.read == [7]


def test_a_bound_merge_with_the_current_config_reads_the_comments_once(monkeypatch) -> None:
    calls = _wire(monkeypatch, cd=True)
    hub = _Hub()
    approved_by, bound, stopped, seen = _call(_args("q1", "c1"), hub)
    assert (approved_by, stopped, seen) == ("octocat", None, SEEN)
    assert bound == merge_approval.BoundNow("p", "q1", "a" * 40, "main", "c1", bound.merger)
    assert hub.read == [7] and calls.approved_by == [SEEN]


def test_without_a_cd_or_a_bound_merge_the_comments_are_not_read(monkeypatch) -> None:
    calls = _wire(monkeypatch, cd=False)
    hub = _Hub()
    assert _call(_args(), hub) == ("octocat", None, None, None)
    assert hub.read == [] and calls.bound_check == [None] and calls.cd_stale == [] and calls.approved_by == [None]


def test_a_bound_merge_with_another_config_does_not_read_the_comments(monkeypatch) -> None:
    stop = {"kind": "config"}
    calls = _wire(monkeypatch, cd=False, bound_stop=stop)
    hub = _Hub()
    approved_by, bound, stopped, _ = _call(_args("q1", "c0"), hub)
    assert (approved_by, stopped) == (None, stop) and bound is not None
    assert hub.read == [] and calls.bound_check == [None] and calls.approved_by == []


def test_a_bound_merge_with_another_config_and_a_cd_pull_reads_for_the_cd(monkeypatch) -> None:
    calls = _wire(monkeypatch, cd=True)
    hub = _Hub()
    _call(_args("q1", "c0"), hub)
    assert hub.read == [7] and calls.bound_check == [SEEN] and calls.cd_stale == [(CD_NOW, SEEN)]


@pytest.mark.parametrize("gate", [production_merge.STOP, production_merge.DEFER])
def test_the_cd_check_is_only_for_the_stale_gate(monkeypatch, gate) -> None:
    calls = _wire(monkeypatch, cd=True, old="古い")
    hub = _Hub()
    assert _call(_args(gate=gate), hub) == ("octocat", None, None, None)
    assert calls.cd_now == 0 and calls.cd_stale == [] and hub.read == []
