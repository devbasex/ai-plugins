"""流してよい範囲（`queue.scope`）の中の Issue を分けると、サブリポジトリ（`queue.sub_repository`）でなくても、残りの Issue が範囲に入り、
必要な理由の行が写る（#7296）。サブリポジトリの動きは `test_run_split_sub_repository` が確かめる。"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from ndf.domains.queue.scope import scope_of
from ndf.domains.run import need_reason, operation, trackers

from .test_run import drive
from .test_run_split import BuiltSplits, _answer, _code, _limit
from .test_run_split_operation import OPERATION
from .test_run_split_sub_repository import NEEDS, _local
from .test_run_split_waiters import FIRST, LAST, MILESTONES, Splits, _split

LABEL, MILESTONE = "label:needs", f"milestone:{MILESTONES[3]}"
INSIDE: dict[str, dict[str, Any]] = {LABEL: {"labels": ["needs"]}, MILESTONE: {"milestone": {"title": MILESTONES[3]}}}
OUTSIDE: dict[str, dict[str, Any]] = {LABEL: {"labels": ["other"]}, MILESTONE: {"milestone": {"title": MILESTONES[4]}}}


def _outside(repo: Path, scope: str, **origin: Any) -> Splits:
    """サブリポジトリでないリポジトリの範囲を `scope` にし、分ける Issue に `origin` を重ねる。"""
    _local(repo, sub_repository=False, scope=scope)
    outside = Splits(repo)
    outside.hub.rows["o/r", 7].update(origin)
    return outside


def _assert_in_plan(repo: Path, outside: Splits, *numbers: int) -> None:
    """計画が使う範囲の判定で、Issue が範囲の中にある。"""
    scope = scope_of(str(repo), os.environ)
    assert scope is not None
    rows = outside.tracker().rows_of(numbers)
    assert [n for n in numbers if trackers.scope_covers(scope, rows[n])] == list(numbers)


@pytest.mark.parametrize("scope", [LABEL, MILESTONE])
def test_範囲の中の_Issue_を分けると_残りも計画の範囲に入る(repo: Path, scope: str) -> None:
    outside = _outside(repo, scope, **INSIDE[scope])
    _split(repo, outside)
    _assert_in_plan(repo, outside, FIRST, LAST)


@pytest.mark.parametrize("scope", [LABEL, MILESTONE])
def test_範囲の外の_Issue_を分けても_残りにラベルもマイルストーンも付けない(repo: Path, scope: str) -> None:
    outside = _outside(repo, scope, **OUTSIDE[scope])
    _split(repo, outside)
    for number in (FIRST, LAST):
        row = outside.hub.rows["o/r", number]
        assert "needs" not in row["labels"] and row["milestone"] is None


def test_範囲を決めていなければ_残りに元の_Issue_のラベルもマイルストーンも付けない(repo: Path) -> None:
    outside = Splits(repo)
    outside.hub.rows["o/r", 7].update(INSIDE[LABEL], **INSIDE[MILESTONE])
    _split(repo, outside)
    for number in (FIRST, LAST):
        row = outside.hub.rows["o/r", number]
        assert "needs" not in row["labels"] and row["milestone"] is None


@pytest.mark.parametrize(("body", "reason"), [(NEEDS, "devbasex/nd-factory#2194"), ("理由の行が無い", None)])
def test_元の_Issue_に必要な理由の行があるときだけ_範囲によらず残りに写す(repo: Path, body: str, reason: str | None) -> None:
    outside = Splits(repo)
    outside.hub.rows["o/r", 7]["body"] = body
    _split(repo, outside)
    assert [need_reason.reason_of(outside.hub.rows["o/r", n]["body"]) for n in (FIRST, LAST)] == [reason] * 2


def test_運用の_Issue_への切り出しでも_範囲に入り_必要な理由が写る(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(operation, "HANDS_OVER", True)
    outside = _outside(repo, LABEL, body=NEEDS, **INSIDE[LABEL])
    outside.split_answer = {**_answer(_code(1)), "operation": OPERATION}
    data = drive(repo, outside)
    assert data["status"] == "done", data["reason"]
    row = outside.hub.rows["o/r", FIRST]
    assert operation.LABEL in row["labels"] and need_reason.reason_of(row["body"]) == "devbasex/nd-factory#2194"
    _assert_in_plan(repo, outside, FIRST)


def test_実装の後の分割でも_範囲に入り_必要な理由が写る(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _limit(repo, 1)
    outside = _outside(repo, LABEL, body=NEEDS, **INSIDE[LABEL])
    built = BuiltSplits(repo)
    monkeypatch.setattr(built, "tracker", outside.tracker)
    data = drive(repo, built)
    assert data["status"] == "done" and data["split"]["built"], data["reason"]
    assert need_reason.reason_of(outside.hub.rows["o/r", LAST]["body"]) == "devbasex/nd-factory#2194"
    _assert_in_plan(repo, outside, FIRST, LAST)
