"""`observe.drop_closed`: 閉じた Issue を計画の項目から外す（#6809 のリファクタリングの前に取った現状固定テスト）。

NOTE: 現状固定。期待値は仕様からでなく、#6809 の時点のコードの出力から取った。
"""

from __future__ import annotations

from typing import Any

from ndf.domains.queue import observe, referee, shape


def _fact(issue: int, closed: bool) -> dict[str, Any]:
    return {"issue": issue, "title": f"題 {issue}", "closed": closed, "blocked_by": []}


def _escalated(issue: int, kind: str) -> dict[str, Any]:
    return {"issue": issue, "kind": kind, "what": "w", "reason": "r"}


def test_閉じた_Issue_をキュー_止まり_質問_上げたもの_続き_題の行から外し_作業場所のリクエストと開いた_Issue_は残す() -> None:
    entry = {
        **shape.new_entry(),
        "queue": [1, 2],
        "stuck": [{"issue": 3, "reason": "s"}, {"issue": 2, "reason": "s"}],
        "asks": [{"issue": 4, "question": "q"}, {"issue": 2, "question": "q"}],
        shape.FACTS: [_fact(1, True), _fact(2, False), _fact(3, True), _fact(4, True), _fact(5, True), _fact(6, True)],
        shape.CONTINUES: [{"issue": 6, "reason": "c"}, {"issue": 2, "reason": "c"}],
        shape.ESCALATED: [_escalated(5, referee.STUCK_KIND), _escalated(6, referee.WORKTREE_KIND), _escalated(2, referee.STUCK_KIND)],
    }
    observe.drop_closed(entry)
    assert entry["queue"] == [2]
    assert entry["stuck"] == [{"issue": 2, "reason": "s"}]
    assert entry["asks"] == [{"issue": 2, "question": "q"}]
    assert entry[shape.CONTINUES] == [{"issue": 2, "reason": "c"}]
    assert entry[shape.ESCALATED] == [_escalated(6, referee.WORKTREE_KIND), _escalated(2, referee.STUCK_KIND)]
    assert [f["issue"] for f in entry[shape.FACTS]] == [2, 6]  # 続きだけ・作業場所のリクエストだけの #6 の題の行は残る


def test_外すものが無ければ_続きと上げたものに閉じた_Issue_が残っても触らない() -> None:
    continues = [{"issue": 7, "reason": "c"}]
    entry = {
        **shape.new_entry(),
        "queue": [2],
        shape.FACTS: [_fact(2, False), _fact(7, True)],
        shape.CONTINUES: continues,
        shape.ESCALATED: [_escalated(7, referee.WORKTREE_KIND)],
    }
    observe.drop_closed(entry)
    assert (entry["queue"], entry[shape.CONTINUES], [f["issue"] for f in entry[shape.FACTS]]) == ([2], continues, [2, 7])
    assert entry[shape.ESCALATED] == [_escalated(7, referee.WORKTREE_KIND)]


def test_前の形の計画で続きの項目が無くても_空の続きを足して外す() -> None:
    entry = {**shape.new_entry(), "queue": [1], shape.FACTS: [_fact(1, True)]}
    del entry[shape.CONTINUES]
    observe.drop_closed(entry)
    assert (entry["queue"], entry[shape.CONTINUES], entry[shape.FACTS]) == ([], [], [])
