"""設定を書いた記録（`settings-changes`）のテストの道具: 記録の行・名前を引けない環境・記録に書けない保存先。"""

from __future__ import annotations

import getpass
import json
import os
from pathlib import Path
from typing import Any

import pytest

from ndf import identity


def records_path() -> Path:
    return identity.state_dir_in(os.environ) / "settings-changes.jsonl"


def records() -> list[dict[str, Any]]:
    path = records_path()
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.is_file() else []


def hide_user_name(monkeypatch: pytest.MonkeyPatch, error: type[Exception] = KeyError) -> str:
    """OS の利用者の名前を引けない環境にし、代わりに記録される名前を返す。`error` は引けないときの例外（3.13 からは OSError）。"""
    for name in ("LOGNAME", "USER", "LNAME", "USERNAME"):
        monkeypatch.delenv(name, raising=False)

    def missing() -> str:
        raise error("uid not found")

    monkeypatch.setattr(getpass, "getuser", missing)
    return f"uid:{os.getuid()}"


def block_records() -> None:
    """記録のファイルの位置にフォルダを置き、追記だけを失敗させる（root でも書けない）。"""
    records_path().mkdir(parents=True)


def assert_unrecorded(got: dict[str, Any], path: Path) -> None:
    """結果が、`path` を書き終えたことと、記録が残っていないことの両方を持つ。"""
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "incomplete")
    assert f"{path} へ書き終えた" in got["summary"]
    assert [(g["kind"], g["name"]) for g in got["gaps"]] == [("record", "settings-changes")]
