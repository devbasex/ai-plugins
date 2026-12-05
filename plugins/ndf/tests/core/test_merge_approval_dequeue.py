"""キューから外す操作の記録（`merge_approval.dequeue_recorded`。PR 5232 の r11-8）。

書き込みは `Publisher` を差し替えて覚え、GitHub へは送らない。
"""

from __future__ import annotations

from types import SimpleNamespace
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


def _publisher(log: list[str], busy: bool, lost: bool = False) -> type:
    """`busy` なら順番を待たない接続の書き込みが空かずに失敗し、`lost` なら受理された後に応答を失う（502）。"""

    class _Published:
        def __init__(self, comment_id: int) -> None:
            self.comment_id = comment_id

    class _Publisher:
        def __init__(self, hub: Any) -> None:
            self.hub = hub

        def via(self, hub: Any) -> _Publisher:
            return _Publisher(hub)

        def comment(self, number: int, body: str) -> _Published:
            if busy and self.hub == "unwaiting":
                raise GitHubError("書き込みの順番がすぐに空かない")
            log.append("intent" if body.startswith(merge_approval.DEQUEUE_MARK + "\n") else "result")
            posted.append(body)
            if lost and self.hub == "unwaiting":
                raise GitHubError("502", status=502)
            return _Published(len(log))

    posted: list[str] = []
    _Publisher.posted = posted  # type: ignore[attr-defined]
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


def test_an_intent_whose_response_was_lost_is_not_posted_twice(monkeypatch) -> None:
    # 外す前の意図の投稿が受理された後に応答を失っても、外した後は同じ操作の ID の意図をコメントから探して結果を結び付け、
    # 意図を 2 件残さない
    log: list[str] = []
    publisher = _publisher(log, busy=False, lost=True)
    monkeypatch.setattr(merge_approval, "Publisher", publisher)
    hub = _Hub(log)
    hub.comments = lambda number: [SimpleNamespace(comment_id=41, body=publisher.posted[0])]  # type: ignore[attr-defined]
    got = merge_approval.dequeue_recorded(hub, 7, 11, "後始末", AT)  # type: ignore[arg-type]
    assert log == ["intent", "dequeue", "result"] and got.recorded and got.result_recorded
    assert merge_approval.render_result(41, REMOVED, AT) in publisher.posted
