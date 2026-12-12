"""計画とレーンの設定を組み立てるテストの共通部品（`ndf.progress.lane`・`ndf.progress.plan` のテストが使う）。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from ndf.progress import model
from ndf.progress.lane import fold

REPO = "https://example.invalid/o/r"
# 席が無いと断られた置き換えの起動の結果（`launch.replace` の偽が返す）
NO_SEAT = {"ok": False, "no_seat": True, "detail": "席が無い"}


def decl(name: str, rows: Any, touches: Any = ("src/a",), after: Any = ()) -> dict[str, Any]:
    """レーンの設定。`rows` は行ごとの課題の番号の並び。"""
    return {
        "name": name,
        "touches": list(touches),
        "after": list(after),
        "rows": [{"kind": "sprint", "issues": list(i)} for i in rows],
    }


def doc(*lanes: dict[str, Any], rules: Any = (), **extra: Any) -> dict[str, Any]:
    """計画の設定（名前は p6）。`extra` は計画の設定のほかの項目。"""
    return {"version": 1, "name": "p6", "rules": list(rules), "lanes": list(lanes), **extra}


def work(name: str, issues: Any, touches: Any = ("src/a",), after: Any = (), **extra: Any) -> dict[str, Any]:
    """スプリント実行計画の作業。`after` は同じ計画の作業の名前、`extra` は `args` など。"""
    body = {"name": name, "issues": list(issues), "touches": list(touches), **extra}
    return {**body, "after": list(after)} if after else body


def sprint_doc(name: str, *works: dict[str, Any], goal: str = "レビューの範囲を絞る") -> dict[str, Any]:
    """スプリント実行計画。"""
    return {"version": 1, "name": name, "goal": goal, "works": list(works)}


def sprint_decl(name: str, sprint_plan: str, after: Any = ()) -> dict[str, Any]:
    """スプリント実行計画を指すレーンの設定（`touches` は書かない）。"""
    return {"name": name, "sprint_plan": sprint_plan, "after": list(after)}


def fold_plan(*drafts):
    """計画の行とレーン a の後ろに `drafts` を書いた事象の並びを畳み込む。"""
    head = [
        model.EventDraft("created", "organizer", fold.PLAN_ROW, payload={"name": "p6", "rules": [], "formats": {}}),
        model.EventDraft("lane_added", "organizer", "a", payload={"machine_id": "m-a", "kind": "sprint", "touches": [], "after": []}),
    ]
    at = datetime(2026, 11, 1, tzinfo=UTC)
    return fold.fold_plan("m1", [model.Event(i, at, d) for i, d in enumerate([*head, *drafts], 1)])
