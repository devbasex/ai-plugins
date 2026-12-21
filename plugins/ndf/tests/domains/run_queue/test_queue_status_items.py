"""`status._repo_items`: Issue の項目に、題・質問の ID・理由・ロックのオーナー・キューの位置・待っている理由を添える。"""

from __future__ import annotations

from typing import Any

import pytest
from ndf.domains.queue import shape, status


# NOTE: 現状固定（#6707 のリファクタリングの前に、項目に添える値の分岐を固定する）。
def test_現状固定_項目の結果ごとに題_質問の_ID_理由_オーナー_位置_待つ理由を添える(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [
        ("running", 1, None),
        ("running", 2, None),
        ("stuck", 3, "止まった"),
        ("asking", 4, "問う"),
        (status.ESCALATED, 5, "上げた"),
        ("locked", 6, "持っている"),
        ("queued", 8, None),
        (status.BLOCKED, 9, None),
        ("asking", 10, "問う"),
        ("running", 11, None),
    ]
    monkeypatch.setattr(status, "_issue_rows", lambda _entry, _asked: rows)
    monkeypatch.setattr(status, "_decision_questions", lambda _main, _entry: {})
    monkeypatch.setattr(status.start_waits, "decisions_of", lambda w: [w] if w["issue"] in (4, 5, 10) else [])
    monkeypatch.setattr(status.decisions, "decision_ids", lambda w, _asked: [] if w["issue"] == 10 else [f"q{w['issue']}"])
    facts = {"reason": {"#1": "先の PR を待つ", "#2": "固まった"}, "merge_phase": {"#1": "waiting_others"}}
    monkeypatch.setattr(status, "running_facts", lambda _main, _entry: facts)
    monkeypatch.setattr(status, "emergency_stops", lambda _main, _entry: {"#2": "緊急停止", "#3": "緊急停止"})
    monkeypatch.setattr(status.verify_cycle, "verified_origins", lambda _entry: {11: {"verifies": [1], "environment": "staging"}})
    monkeypatch.setattr(status, "_waiting_reasons", lambda _entry, n, common, _own: [{"kind": f"{n}:{','.join(common)}"}])
    entry: dict[str, Any] = {
        **shape.new_entry(),
        "queue": [7, 8],
        "locked": [{"issue": 6, "machine": "a", "step": "check", "progressed_at": "t", "extra": 1}],
        shape.FACTS: [{"issue": 1, "title": "一"}, {"issue": 8, "title": "八"}],
        shape.WAITS: [{"issue": 4}, {"issue": 5}, {"issue": 10}, {"issue": 12}],
    }
    got = [i for i in status._repo_items("o/x", entry, ["slot"]) if i["kind"] == "issue"]
    extras = [{k: v for k, v in i.items() if k not in ("kind", "repo", "result")} for i in got]
    assert extras == [
        {"name": "#1", "reason": "先の PR を待つ", "title": "一", "merge_phase": "waiting_others"},
        {"name": "#2", "reason": "緊急停止", "title": None},
        {"name": "#3", "reason": "緊急停止", "title": None},
        {"name": "#4", "reason": "問う", "title": None, "asks": ["q4"]},
        {"name": "#5", "reason": "上げた", "title": None, "asks": ["q5"]},
        {"name": "#6", "reason": "持っている", "title": None, "holder": {"machine": "a", "step": "check", "progressed_at": "t"}},
        {"name": "#8", "reason": None, "title": "八", "position": 2, "waits": [{"kind": "8:slot"}]},
        {"name": "#9", "reason": None, "title": None, "position": None, "waits": [{"kind": "9:slot"}]},
        {"name": "#10", "reason": "問う", "title": None},
        {"name": "#11", "reason": None, "title": None, "verifies": [1], "environment": "staging"},
    ]
