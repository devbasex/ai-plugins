"""キューから外す操作の記録（`merge_approval.dequeue_recorded`。PR 5232 の r11-8）。

書き込みは `Publisher` を差し替えて覚え、GitHub へは送らない。
"""

from __future__ import annotations

from typing import Any

from ndf.adapters.github import GitHubError
from ndf.adapters.github_merge import REMOVED, Dequeued
from ndf.core import merge_approval

AT = "2026-12-05T00:00:00Z"


class _Hub:
    """外す操作だけを持つ GitHub の代わり。`unwaiting` は順番を待たない接続の目印を返す。"""

    def __init__(self, log: list[str]) -> None:
        self.log = log

    def unwaiting(self) -> str:
        return "unwaiting"

    def dequeue(self, number: int, entry_at: Any = None, keep: Any = None) -> Dequeued:
        self.log.append("dequeue")
        return Dequeued(REMOVED, entry_at=entry_at)


def _publisher(log: list[str], busy: bool) -> type:
    class _Published:
        def __init__(self, comment_id: int) -> None:
            self.comment_id = comment_id

    class _Publisher:
        def __init__(self, hub: Any) -> None:
            self.hub = hub

        def comment(self, number: int, body: str) -> _Published:
            if busy and self.hub == "unwaiting":
                raise GitHubError("書き込みの順番がすぐに空かない")
            log.append("intent" if body == merge_approval.render_intent(AT, 11, "後始末") else "result")
            return _Published(len(log))

    return _Publisher


def test_an_intent_not_written_before_dequeue_is_written_after_it_with_the_result(monkeypatch) -> None:
    # 外す前に意図を書けなくても外し、外した後に根拠の意図と結果を記録する（どの承認で、どの項目を外したかを残す）
    log: list[str] = []
    monkeypatch.setattr(merge_approval, "Publisher", _publisher(log, busy=True))
    got = merge_approval.dequeue_recorded(_Hub(log), 7, 11, "後始末", AT)  # type: ignore[arg-type]
    assert log == ["dequeue", "intent", "result"] and got.recorded and got.result_recorded


def test_an_intent_is_written_before_dequeue_when_the_order_is_free(monkeypatch) -> None:
    log: list[str] = []
    monkeypatch.setattr(merge_approval, "Publisher", _publisher(log, busy=False))
    got = merge_approval.dequeue_recorded(_Hub(log), 7, 11, "後始末", AT)  # type: ignore[arg-type]
    assert log == ["intent", "dequeue", "result"] and got.recorded and got.result_recorded
