"""`status._repo_items`: Issue の項目に、題・質問の ID・理由・ロックのオーナー・キューの位置・待っている理由を添える。"""

from __future__ import annotations

import io
from typing import Any

import pytest
from ndf.contracts import result
from ndf.domains.queue import issue_rows, shape, start_waits, status
from ndf.domains.run import human_guide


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
        (issue_rows.BLOCKED, 9, None),
        ("asking", 10, "問う"),
        ("running", 11, None),
    ]
    monkeypatch.setattr(issue_rows, "issue_rows", lambda _entry, _asked: rows)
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
        shape.WAITS: [{"issue": n, "awaiting": []} for n in (4, 5, 10, 12)],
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


NO_GUIDE = dict.fromkeys(human_guide.Guide._fields)


def _human_item(wait: dict[str, Any]) -> dict[str, Any]:
    """条件待ちの行 `wait` を持つ計画の、`--status` の項目。"""
    (item,) = status._repo_items("o/x", {**shape.new_entry(), shape.WAITS: [wait]}, [])
    return item


def test_人の作業待ちの項目は_済んでいない人の行を_1_件ずつ_文と手順と行える場所と元の_Issue_に分けて持つ() -> None:
    guide = human_guide.Guide("https://example.com/list", "絞り込みを押す", "件数が減る", "特定の OS の実機", "Safari", "iPhone")
    guided = human_guide.with_guide("human: 件数を見る", guide)
    rows = [f"{guided}（#3・PR #5）", guided, "human: 起動を見る（#4・PR #6）", "[x] human: 済んだ作業", "after: #9"]
    body = "## 着手の条件\n\n" + "\n".join(f"- {r}" for r in rows) + "\n"
    item = _human_item(start_waits.refreshed_waits([{"number": 50, "updated_at": "t", "body": body}], [])[0])
    assert item["human_rows"] == [
        {"text": "件数を見る", **guide._asdict(), "issue": 3},
        {"text": "件数を見る", **guide._asdict(), "issue": 50},
        {"text": "起動を見る", **NO_GUIDE, "issue": 4},
    ]
    assert item["reason"] == f"{' / '.join(rows[:3])}。{start_waits.HUMAN_DONE_EACH}"
    # 結果のスキーマに合わなければ、conftest の確かめが落とす
    result.emit(result.result("supervisor", "ok", "s", [item]), stream=io.StringIO())


@pytest.mark.parametrize("text", ["実機で確かめる", "実機で確かめる 【開く所】 一覧の画面"], ids=["手順が無い", "手順が書きかけ"])
def test_前の形の計画に残った手順の無い人の行は_手順と行える場所を空の値にして出す(text: str) -> None:
    old = {"issue": 5, "updated_at": "t", "progress": None, "awaiting": [{"kind": "human", "text": text, "checked": False, "met": False}]}
    assert _human_item(old)["human_rows"] == [{"text": text, **NO_GUIDE, "issue": 5}]


def test_人の行が残らない条件待ちの項目は_分けた形を持たない() -> None:
    body = "## 着手の条件\n\n- after: #9\n"
    assert "human_rows" not in _human_item(start_waits.refreshed_waits([{"number": 5, "updated_at": "t", "body": body}], [])[0])
