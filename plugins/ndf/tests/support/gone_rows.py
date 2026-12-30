"""公開の設定から外したキー（#7719）の作り物の行を、改名表へ差し込むテストの道具。設定のファイルの置き方も持つ。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from ndf.contracts import settings_renames
from ndf.core import settings as core

# 今のスキーマに無い名前にする（外した後の形。実際に外すキーが決まっても、このテストは変わらない）
DAYS = "queue.sample_days"
FULL = "queue.sample_full"
SESSIONS = "review.sample_sessions"
ROWS = [
    {
        "id": "sample-days",
        "file": "scoped-settings",
        "old": "/queue/sample_days",
        "new": None,
        "issue": 7719,
        "reason": "internal",
        "then": 90,
    },
    {"id": "sample-full", "file": "scoped-settings", "old": "/queue/sample_full", "new": None, "issue": 7719, "reason": "constant"},
    {"id": "sample-sessions", "file": "review", "old": "/sample_sessions", "new": None, "issue": 7719, "reason": "unused", "then": False},
]


def put_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    """改名表の 2 つの読み手の両方に、今の行と作り物の行を返させる。"""
    rows = [*core._rename_rows(), *ROWS]
    monkeypatch.setattr(core, "_rename_rows", lambda: rows)
    monkeypatch.setattr(settings_renames, "rows", lambda _error, rel=settings_renames.TABLE: rows)


def write_settings(path: Path, data: dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": 1, **data}), encoding="utf-8")
    return path
