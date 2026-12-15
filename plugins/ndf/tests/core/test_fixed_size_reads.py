"""決まったバイト数だけ読む 2 か所（`places.read_checkout_id` と `issues_ask.refusal_secret`）の今の振る舞いを固定する（I-005）。

読み方を 1 つの関数へまとめても、読む量・リンクや特殊なファイルの拒み方・停止の種類が変わらないことを確かめる。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ndf.core import places

ID = "0123456789abcdef" * 2


@pytest.fixture
def main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """ファイルの配置先をテスト用のディレクトリへ差し替える。読み取りとキーの作成は実ファイルで確かめる（Git は起動しない）。"""
    path = (tmp_path / "r").resolve()
    path.mkdir()

    def placed(row: str, cwd: Path, env: object = None) -> Path:
        assert cwd == path
        found = path / places.file_relpath(row)
        found.parent.mkdir(parents=True, exist_ok=True)
        return found

    monkeypatch.setattr(places, "file_path", placed)
    monkeypatch.setattr(places, "prepare_file", placed)
    return path


# --- read_checkout_id ----------------------------------------------------------------------------------


# --- refusal_secret ------------------------------------------------------------------------------------
