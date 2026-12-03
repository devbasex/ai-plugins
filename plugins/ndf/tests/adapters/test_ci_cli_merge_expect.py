"""`ndf ci merge` が `GitHub.merge` へ渡す確認条件（`MergeExpect`）の組み立て（I-001 の書き換えの前に今の振る舞いを固定する）。

通常のマージ（`_Reading.expect`）とキュー専用のマージ（`ci_plan.queue_merge` の `send`）は、どちらも読んだ PR の base・HEAD・
プロジェクトのファイル・マージ先の設定の oid・`rejudge` を入れる。承認を省いた PR（`held.outside`）だけ `before_verify` に
`rejudge.before_verify` を入れる。キュー専用は `always` がいつも真で、`before_enqueue` と `queue_only` を持つ。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from ndf import ci_cli, ci_plan, ci_queue
from ndf.adapters.github_merge import MergeExpect
from ndf.core import merge_approval, merge_method

TARGET = merge_approval.MergeTarget("o/r", 7, "main", "a" * 40)


def _pull() -> SimpleNamespace:
    return SimpleNamespace(number=7, head_sha="a" * 40, base_ref="main")


def _pair(oid: str = "c1") -> SimpleNamespace:
    return SimpleNamespace(base=SimpleNamespace(oid=oid))


def _verify() -> tuple[str, ...]:
    return ("v1",)


def _rejudge(outside: bool, bound: Any = None) -> SimpleNamespace:
    return SimpleNamespace(held=SimpleNamespace(outside=outside, bound=bound), before_verify=_verify, verdict="v", approved_by=None)


def _reading(oid: str = "c1") -> Any:
    return ci_cli._Reading(_pull(), TARGET, _pair(oid))


@pytest.mark.parametrize("always", [True, False])
def test_the_expect_carries_the_read_pull_and_the_config_oid(always: bool) -> None:
    rejudge = _rejudge(outside=False)
    reading = _reading("c9")
    got = reading.expect(rejudge, always=always)
    assert isinstance(got, MergeExpect)
    assert got.pull is reading.pull
    assert (got.base, got.head, got.config_path, got.config_oid) == ("main", "a" * 40, ci_cli.PROJECT_FILE, "c9")
    assert got.rejudge is rejudge
    assert got.always is always
    assert got.before_enqueue is None
    assert got.queue_only is False


def test_the_expect_reads_the_history_only_for_an_outside_pull() -> None:
    inside = _reading().expect(_rejudge(outside=False), always=False)
    assert inside.before_verify is not _verify
    assert inside.before_verify() == ()
    outside = _reading().expect(_rejudge(outside=True), always=True)
    assert outside.before_verify is _verify


class _Hub:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    def viewer(self) -> str:
        return "me"

    def merge(self, number: int, **kwargs: Any) -> str:
        self.sent.append({"number": number, **kwargs})
        return "outcome"


def _queue_send(monkeypatch: pytest.MonkeyPatch, outside: bool) -> tuple[_Hub, Any]:
    captured: dict[str, Any] = {}
    monkeypatch.setattr(ci_queue, "merge_bound", lambda waiting, pair: captured.setdefault("w", waiting) and "done")
    hub = _Hub()
    args = SimpleNamespace(method="merge", method_required=True, argv=["merge"], budget=1)
    ci_plan.queue_merge(args, hub, _reading("c3"), _rejudge(outside, bound=object()), "b" * 40, merge_method.CHECKED)
    return hub, captured["w"]


@pytest.mark.parametrize("outside", [True, False])
def test_the_queue_send_builds_a_queue_only_expect_that_always_rejudges(monkeypatch, outside: bool) -> None:
    hub, waiting = _queue_send(monkeypatch, outside)
    before = object()
    assert waiting.send(before) == "outcome"
    (sent,) = hub.sent
    assert (sent["number"], sent["expect_head"], sent["method"]) == (7, "b" * 40, "merge")
    got = sent["expect"]
    assert isinstance(got, MergeExpect)
    assert (got.base, got.head, got.config_path, got.config_oid) == ("main", "a" * 40, ci_cli.PROJECT_FILE, "c3")
    assert got.always is True
    assert got.before_enqueue is before
    assert got.queue_only is True
    assert (got.before_verify is _verify) is outside
    assert got.release is None  # キューの検査の経路は PR の ID で外す（#5099）
