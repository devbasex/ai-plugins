"""キューから外す操作の記録（`merge_approval.dequeue_recorded`）と、外された側の読み取り（`removed_by_other`）。

書き込みは `Publisher` を差し替えて覚え、GitHub へは送らない。
"""

from __future__ import annotations

from typing import Any

from ndf.adapters.github import GitHubError
from ndf.adapters.github_merge import ENTRY_CHANGED, REMOVED, Dequeued
from ndf.core import merge_approval
from ndf.core.merge_approval import QueueEntry, QueueIntent, QueueRecords, QueueResult

AT, OTHER_AT, OLDEST_AT = "2026-12-05T00:00:00Z", "2026-12-04T00:00:00Z", "2026-12-03T00:00:00Z"


class _Hub:
    def __init__(self, log: list[str]) -> None:
        self.log = log

    def dequeue(self, number: int, entry_at: Any = None, keep: Any = None) -> Dequeued:
        self.log.append("dequeue")
        return Dequeued(REMOVED, entry_at=entry_at)


def _publisher(log: list[str], fails: bool) -> type:
    """`fails` なら意図の記録の書き込みが失敗する。"""

    class _Published:
        def __init__(self, comment_id: int) -> None:
            self.comment_id = comment_id

    class _Publisher:
        def __init__(self, hub: Any) -> None:
            self.hub = hub

        def comment(self, number: int, body: str) -> _Published:
            if fails:
                raise GitHubError("書けない")
            log.append("intent" if body.startswith(merge_approval.DEQUEUE_MARK + "\n") else "result")
            return _Published(len(log))

    return _Publisher


def test_the_intent_is_written_before_dequeue_and_the_result_after_it(monkeypatch) -> None:
    log: list[str] = []
    monkeypatch.setattr(merge_approval, "Publisher", _publisher(log, fails=False))
    got = merge_approval.dequeue_recorded(_Hub(log), 7, 11, "後始末", AT)  # type: ignore[arg-type]
    assert log == ["intent", "dequeue", "result"] and got.recorded and got.result_recorded


def test_the_pull_is_dequeued_even_when_the_intent_cannot_be_written(monkeypatch) -> None:
    log: list[str] = []
    monkeypatch.setattr(merge_approval, "Publisher", _publisher(log, fails=True))
    got = merge_approval.dequeue_recorded(_Hub(log), 7, 11, "後始末", AT)  # type: ignore[arg-type]
    assert log == ["dequeue"] and not got.recorded and not got.result_recorded


def _entry(comment_id: int, entry_at: str) -> QueueEntry:
    return QueueEntry(comment_id, 5, 4, None, entry_at, 1)


def test_an_open_intent_older_than_the_previous_entry_does_not_keep_the_departure_pending() -> None:
    # 応答を失って結果の無い意図が、前の項目の結び付けより前の別の項目のものなら、今の項目の離脱を「外す側の応答待ち」にしない（r12-8）
    records = QueueRecords(entries=(_entry(4, OTHER_AT), _entry(10, AT)), intents=(QueueIntent(3, OLDEST_AT, 9),))
    assert merge_approval.removed_by_other(records, AT, 5) == (False, False)


def test_an_open_intent_for_the_previous_entry_keeps_the_departure_pending() -> None:
    # 外す側が照会で前の項目を確かめた後、外す変更の前に今の項目へ入れ替わると、意図の項目でなく今の項目が外れる（r13-4）
    records = QueueRecords(entries=(_entry(2, OTHER_AT), _entry(10, AT)), intents=(QueueIntent(3, OTHER_AT, 9),))
    assert merge_approval.removed_by_other(records, AT, 5) == (False, True)


def test_an_entry_changed_result_carrying_this_entry_does_not_settle_its_open_intents() -> None:
    # `entry_changed` の結果は外さずに今の項目の追加時刻を持つだけなので、この項目の未完了の意図を待ち続ける（r13-3）
    records = QueueRecords(
        entries=(_entry(10, AT),),
        intents=(QueueIntent(11, OTHER_AT, 9), QueueIntent(13, AT, 8)),
        results=(QueueResult(12, 11, ENTRY_CHANGED, AT),),
    )
    assert merge_approval.removed_by_other(records, AT, 5) == (False, True)


def test_an_open_unchecked_intent_older_than_the_entry_does_not_keep_the_departure_pending() -> None:
    records = QueueRecords(entries=(_entry(10, AT),), intents=(QueueIntent(3, None, 9),))
    assert merge_approval.removed_by_other(records, AT, 5) == (False, False)


def test_an_open_intent_is_settled_by_a_completed_removal_of_the_same_entry() -> None:
    # 同じ項目の除外が別の操作で完了していれば、応答を失った意図を待たない（完了済みの操作と照らす。r12-8）
    records = QueueRecords(
        entries=(_entry(10, AT),),
        intents=(QueueIntent(11, AT, 9), QueueIntent(12, AT, 9)),
        results=(QueueResult(13, 12, REMOVED, AT),),
    )
    assert merge_approval.removed_by_other(records, AT, 5) == (True, False)


def test_an_open_intent_for_the_entry_still_keeps_the_departure_pending() -> None:
    records = QueueRecords(entries=(_entry(10, AT),), intents=(QueueIntent(11, AT, 9), QueueIntent(12, None, 9)))
    assert merge_approval.removed_by_other(records, AT, 5) == (False, True)
