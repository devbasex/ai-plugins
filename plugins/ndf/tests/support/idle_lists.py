"""一覧（`idle_listed`）を書くテストの共通部品（`ndf.progress.plan` のテストが使う）。"""

from __future__ import annotations

from typing import Any

from ndf.progress import model
from ndf.progress.plan import idle


def list_idle(conn: Any, pid: str, issues: Any, ended_seq: int = 0) -> Any:
    """一覧（`idle_listed`）を書く。中身は `idle.relist` が書く形で、GitHub を読まない。"""
    items = [{"issue": n, "title": f"課題 {n}", "milestone": "01 a", "milestone_order": 1} for n in issues]
    at = "2026-11-29T00:00:00+00:00"
    body = {"items": items, "ended_seq": ended_seq, "milestones": [1], "fetch_seq": 0, "fetched_at": at, "listed_at": at}
    return idle._append(conn, pid, [model.EventDraft("idle_listed", "organizer", payload=body)])[-1]
