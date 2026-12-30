"""`ndf supervisor --status` に出す、ほかの人の書いた Issue の文の扱い（#7751）。`status` が呼ぶ。外の口（GitHub・AI）は読まない。

- メンバーの一覧を使えない理由（`issue_members`）。Issue の承認の守りが Off のリポジトリは、一覧を使わないので出さない
- 開発中の Issue の、開発に渡していないコメントの件数。`ndf run` が最後に数えて記録に残したもの（`issue_comments.COMMENTS_LEFT`）
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from ndf.core import places, tracker
from ndf.domains.run import issue_comments, issue_gate, issue_members, report

MEMBERS_FAULT, COMMENTS_LEFT = "members_fault", issue_comments.COMMENTS_LEFT


def repo_notes(main: str, entry: Mapping[str, Any]) -> dict[str, Any]:
    """リポジトリ 1 つの `metrics.repos` の行に足す値。"""
    return {MEMBERS_FAULT: _members_fault(Path(main)), COMMENTS_LEFT: _comments_left(Path(main), entry)}


def _members_fault(main: Path) -> Optional[str]:
    if not issue_gate.is_on(main):
        return None
    on_github = tracker.kind_of(main) != tracker.REDMINE
    return issue_members.read_members(0, on_github, datetime.now(timezone.utc)).fault  # 使えない理由は、本人がだれかによらない


def _comments_left(main: Path, entry: Mapping[str, Any]) -> list[dict[str, Any]]:
    """流している・止まった・回答を待つ Issue のうち、渡していないコメントがあるものの番号と件数。"""
    numbers = {*entry["running"], *(row["issue"] for key in ("stuck", "asks") for row in entry[key])}
    if not numbers:
        return []
    try:
        records = report.issue_records(places.resolve("ndf-run", main), sorted(numbers))
    except places.PlaceError:  # ファイル: 消えたリポジトリの記録は読めない。ほかの項目はそのまま出す
        return []
    return [
        {"issue": d["issue"], "left": d[issue_comments.COMMENTS_LEFT]}
        for d in records
        if issue_comments.COMMENTS_LEFT in d and d[issue_comments.COMMENTS_LEFT]
    ]


def notes_said(metrics: Mapping[str, Any]) -> list[str]:
    """計画の状態の要約に足す文。同じ理由のリポジトリは 1 文にまとめる。"""
    faults: dict[str, list[str]] = {}
    for row in metrics["repos"]:
        if row[MEMBERS_FAULT] is not None:
            faults.setdefault(row[MEMBERS_FAULT], []).append(row["repo"])
    left = [
        f"{row['repo']} の {tracker.shown_ref(row['repo'], one['issue'])}（{one['left']}）"
        for row in metrics["repos"]
        for one in row[COMMENTS_LEFT]
    ]
    said = [f"。{why}（{'・'.join(repos)}）" for why, repos in faults.items()]
    return said + ([f"。開発に渡していないコメントがある: {'、'.join(left)}"] if left else [])
