"""`ndf run` のテストが共有するもの: 起点のリポジトリ（`repo`）と、名前を添えて打つ git。テストごとに記録の DBOS を閉じる。"""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest
from ndf.domains.run import record
from ndf.domains.run.outside import Outside


def git(cwd: Path, *args: str) -> str:
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    return subprocess.run(["git", *who, *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for key in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME"):
        monkeypatch.setenv(key, "t")
    for key in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL"):
        monkeypatch.setenv(key, "t@example.com")
    seed, main = tmp_path / "seed", tmp_path / "main"
    (seed / ".ndf").mkdir(parents=True)
    (seed / ".ndf/project.json").write_text(json.dumps({"test": {"suites": [{"name": "l", "kind": "lint", "command": "lint"}]}}))
    (seed / "a.txt").write_text("0\n")
    git(seed, "init", "-b", "main")
    git(seed, "add", "-A")
    git(seed, "commit", "-m", "始め")
    git(tmp_path, "clone", "--bare", str(seed), "origin.git")
    git(tmp_path, "clone", str(tmp_path / "origin.git"), str(main))
    return main


@pytest.fixture
def own_tmux(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """tmux のサーバーのソケットを、利用者のものと混ざらない一時のディレクトリに置く。

    ソケットのパスは 108 バイトまでなので、長さが `TMPDIR` で変わる `tmp_path` を使わず `/tmp` の直下に作る（#7817）。"""
    sockets = tempfile.mkdtemp(prefix="ndf-tmux-", dir="/tmp")
    monkeypatch.setenv("TMUX_TMPDIR", sockets)
    monkeypatch.delenv("TMUX", raising=False)
    yield
    shutil.rmtree(sockets, ignore_errors=True)


@pytest.fixture(autouse=True)
def _design_first_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """設計書か画面モックを先に作るかの判定（既定は On。#7281）を止め、ほかの工程だけを確かめる。判定を確かめるファイルは、同じ名前の fixture で上書きする。"""
    monkeypatch.setenv("NDF_FEATURE_DESIGN_FIRST", "0")


@pytest.fixture(autouse=True)
def _issue_approval_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """ほかの人の文を確かめる守り（既定は On。#7683）を止め、ほかの工程だけを確かめる。守りを確かめるファイルは、環境変数を消して既定に戻す。"""
    monkeypatch.setenv("NDF_FEATURE_ISSUE_APPROVAL", "0")


@pytest.fixture(autouse=True)
def _no_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    """承認を引き継ぐ元の Issue を GitHub に探しに行かない。引き継ぎは test_run_inherited_approval で確かめる（#7253）。"""
    monkeypatch.setattr(Outside, "naming_issues", lambda self, number: [])


@pytest.fixture(autouse=True)
def _close_record():
    yield
    record.stop_dbos()
    # DBOS のログは最初に起動したときの sys.stderr（capsys の写し）を持ち続け、次のテストで閉じたストリームへ書いて落ちる。
    # 出し先を外し、次の起動で今の sys.stderr へ作り直させる
    logging.getLogger("dbos").handlers.clear()


@pytest.fixture(autouse=True)
def _no_metric_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    """指標を測る外のツール（uvx・npx）を、テストの偽物の外では起動しない。"""
    from ndf.domains.run import codemetrics

    monkeypatch.setattr(codemetrics, "which", lambda name: None)


@pytest.fixture(autouse=True)
def _no_lock_marks(monkeypatch: pytest.MonkeyPatch) -> None:
    """ロックの補助のラベルと担当者・本文の追記・Issue の状態・マージ済みの PR・PR の宛て先・CI と衝突の読み取り（GitHub）を、テストの偽物の外では送らない。"""
    from ndf.domains.run.outside import Outside

    monkeypatch.setattr(Outside, "mark_running", lambda self, number, who, on: None)
    monkeypatch.setattr(Outside, "take_charge", lambda self, number: None)
    monkeypatch.setattr(Outside, "issue_closed", lambda self, number: False)
    monkeypatch.setattr(Outside, "is_operation", lambda self, number: False)
    monkeypatch.setattr(Outside, "merged_pull", lambda self, branch: None)
    monkeypatch.setattr(Outside, "pull_base", lambda self, pr: None)
    monkeypatch.setattr(Outside, "ended_pull", lambda self, pr: None)
    monkeypatch.setattr(Outside, "ci_checks", lambda self, commit: [])
    monkeypatch.setattr(Outside, "can_merge", lambda self, pr, head, checks, repaired: False, raising=False)
    monkeypatch.setattr(Outside, "fallen_log", lambda self, head, checks: None, raising=False)
    monkeypatch.setattr(Outside, "append_to_issue", lambda self, number, section: None)
