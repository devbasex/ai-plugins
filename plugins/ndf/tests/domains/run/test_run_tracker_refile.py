"""負債のリファクタリングの Issue の書き直しを、Redmine が管理先のリポジトリでも同じ口で行う（#6534）。偽の Redmine に対して確かめる。"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from tickets_world import joined

from ndf.domains.run import trackers


def test_redmine_refile_rewrites_subject_and_body_and_comment_adds_a_note(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path / "main")], check=True)  # 本文の書き換えのロックはリポジトリの保存先に置く
    w = joined(tmp_path, monkeypatch)
    w.fake.add(7, subject="リファクタリング: sample v1.2.3 までに溜まった複雑さと重複を減らす", description="前の測定")
    filed = trackers.open_tracker(w.main, lambda: pytest.fail("GitHub は使わない"))
    filed.refile(7, "リファクタリング: sample v1.2.4 までに溜まった複雑さと重複を減らす", "最新の測定")
    filed.comment(7, "v1.2.3 の測定を v1.2.4 の測定へ書き直した")
    ticket = w.fake.issues[7]
    assert ticket["subject"] == "リファクタリング: sample v1.2.4 までに溜まった複雑さと重複を減らす"
    assert ticket["description"].strip() == "最新の測定"
    assert [row["title"] for row in filed.open_rows()] == [ticket["subject"]]
    assert any("v1.2.3 の測定を v1.2.4 の測定へ書き直した" in j.get("notes", "") for j in ticket["journals"])
