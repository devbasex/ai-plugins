"""`ndf supervisor --status` に出す、メンバーの一覧を使えない理由と、開発に渡していないコメントの件数（#7751）。"""

from __future__ import annotations

import io
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.contracts import result
from ndf.domains.queue import issue_notes, plan, shape, status
from ndf.domains.queue.scope import ALL, AUTHORS
from ndf.domains.run import issue_comments, issue_gate, issue_members


@pytest.fixture(autouse=True)
def place(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """メンバーの一覧の保存先（始めは無い）。オーナーは、テストを流す利用者とする。承認の守りは On にする。"""
    monkeypatch.setattr(issue_gate, "is_on", lambda _main: True)
    path = tmp_path / "members.json"
    monkeypatch.setattr(issue_members, "PLACE", path)
    monkeypatch.setattr(issue_members, "OWNER_UID", os.getuid())
    return path


def _list_text(age: timedelta) -> str:
    at = (datetime.now(timezone.utc) - age).isoformat()
    return json.dumps({"version": 1, "confirmed_at": at, "github_user_ids": ["1"], "unlinked": 0})


def _status(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, records: tuple[dict[str, Any], ...] = (), **entry: Any) -> dict[str, Any]:
    """計画にリポジトリが 1 つあるときの `--status` の結果。`records` は `ndf run` の記録。"""
    state = {**shape.initial(), "repos": {str(tmp_path): {**shape.new_entry(), AUTHORS: ALL, **entry}}}
    monkeypatch.setattr(status.plan, "last_cycle", lambda _folder: plan.Cycle("queue-cycle-1", "SUCCESS", 1, state))
    monkeypatch.setattr(status, "running_facts", lambda _main, _entry: {"reason": {}, "merge_phase": {}})
    monkeypatch.setattr(status.places, "resolve", lambda kind, _main: tmp_path / kind)  # `tmp_path` は git のリポジトリでない
    monkeypatch.setattr(issue_notes.report, "issue_records", lambda _folder, numbers: [r for r in records if r["issue"] in numbers])
    got = status.state_result("supervisor", tmp_path, None)
    result.emit(got, stream=io.StringIO())  # 結果のスキーマに合わなければ、conftest の確かめが落とす
    return got


@pytest.mark.parametrize(
    ("text", "why"),
    [(None, "一覧が無い"), ("{", "一覧を読めない"), (_list_text(timedelta(hours=25)), "24 時間より古い")],
    ids=["無い", "読めない", "古い"],
)
def test_メンバーの一覧を使えないと_理由が出る(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, place: Path, text: Optional[str], why: str
) -> None:
    if text is not None:
        place.write_text(text, encoding="utf-8")
        place.chmod(0o644)
    got = _status(tmp_path, monkeypatch)
    assert why in got["summary"] and why in got["metrics"]["repos"][0][issue_notes.MEMBERS_FAULT]


def test_一覧を使えて_渡していないコメントも無ければ_何も足さない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, place: Path) -> None:
    place.write_text(_list_text(timedelta(hours=1)), encoding="utf-8")
    place.chmod(0o644)
    got = _status(tmp_path, monkeypatch, ({"issue": 1, issue_comments.COMMENTS_LEFT: ""}, {"issue": 2}), running=[1, 2])
    row = got["metrics"]["repos"][0]
    assert (row[issue_notes.MEMBERS_FAULT], row[issue_notes.COMMENTS_LEFT]) == (None, [])
    assert issue_notes.notes_said(got["metrics"]) == []


def test_承認の守りが_Off_なら_使わない一覧の理由を出さない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(issue_gate, "is_on", lambda _main: False)
    assert _status(tmp_path, monkeypatch)["metrics"]["repos"][0][issue_notes.MEMBERS_FAULT] is None


def test_開発中の_Issue_ごとに_渡していないコメントの件数が出る(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    records = tuple({"issue": n, issue_comments.COMMENTS_LEFT: f"頼みの無いもの {n} 件"} for n in (1, 2, 3, 4))
    entry = {"running": [1], "stuck": [{"issue": 2, "reason": "止まった"}], "asks": [{"issue": 3, "question": "問う"}], "queue": [4]}
    got = _status(tmp_path, monkeypatch, records, **entry)
    left = got["metrics"]["repos"][0][issue_notes.COMMENTS_LEFT]
    assert left == [{"issue": n, "left": f"頼みの無いもの {n} 件"} for n in (1, 2, 3)]  # まだ流していない #4 は出さない
    assert all(f"#{n}（頼みの無いもの {n} 件）" in got["summary"] for n in (1, 2, 3))
