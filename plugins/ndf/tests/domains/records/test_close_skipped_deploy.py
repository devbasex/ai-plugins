"""`ndf records close-check --verification` はデプロイを飛ばした実行の記録だけを受ける（#4735 の決定 2・Task 16。`--skipped-deploy`）。"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from ndf import cli
from ndf.adapters import git
from ndf.contracts import result
from ndf.core import durable, places
from ndf.progress import command, model, store


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """git を起動しない作業ディレクトリ（`git init` しない）。リポジトリの根・保存先・リポジトリの識別を固定の値にする。"""
    root = tmp_path / "r"
    root.mkdir()
    saved = tmp_path / "store"
    monkeypatch.setattr(git.Git, "toplevel", lambda self: root)
    monkeypatch.setattr(command, "store_root_of", lambda _cwd: saved)
    monkeypatch.setattr(command, "repo_id", lambda _cwd: "https://example.invalid/o/r")
    monkeypatch.setattr(places, "checkout_id", lambda _cwd: "0" * 32)  # git を起動しないので、チェックアウトの識別も固定する
    monkeypatch.chdir(root)
    yield root
    durable.release_store(saved)


def _machine(repo: Path, capsys: pytest.CaptureFixture[str], name: str, skip_deploy: bool = False) -> str:
    """課題 7 のステートマシン。`skip_deploy` なら、条件が偽のときに流れが書く事象でデプロイの工程を飛ばす。"""
    assert command.main(["new", name, "--mode", "standard", "--issues", "7"]) == 0
    tid = json.loads(capsys.readouterr().out.strip().splitlines()[-1])["metrics"]["machine_id"]
    if skip_deploy:
        root = command.store_root_of(repo)
        with store.open_store(store.default_url(root), root) as st:
            command._append(
                st, tid, lambda rev, snap, events: [model.EventDraft("skipped", "workflow", "デプロイ", reason="条件が偽", rev=rev)]
            )
    return tid


def _close_check(repo: Path, capsys, last_result, machine: str | None, state_machine: str | None, issue: int = 7) -> dict:
    record = {"version": "1.2.3", "issues": [{"number": issue, "result": "passed", "evidence": "確かめた"}]}
    record |= {"state_machine": state_machine} if state_machine else {}
    path = repo.parent / "verification.json"
    path.write_text(json.dumps(record), encoding="utf-8")
    argv = ["records", "--cwd", str(repo), "close-check", str(issue), "--verification", str(path)]
    code = cli.main([*argv, *(("--skipped-deploy", machine) if machine else ())])
    got = last_result(capsys.readouterr().out)
    assert result.errors(got, code) == []
    return got


def test_close_check_accepts_the_record_of_a_run_that_skipped_the_deploy(repo: Path, capsys, last_result) -> None:
    skipped = _machine(repo, capsys, "s1", skip_deploy=True)
    got = _close_check(repo, capsys, last_result, skipped, skipped)
    assert got["status"] == "ok" and got["items"][0]["closable"] is True


def test_close_check_refuses_records_it_cannot_tie_to_a_skipped_deploy(repo: Path, capsys, last_result) -> None:
    skipped = _machine(repo, capsys, "s1", skip_deploy=True)
    deployed = _machine(repo, capsys, "s2")
    for machine, state_machine, issue in [
        (None, skipped, 7),  # ID なし
        (deployed, deployed, 7),  # デプロイを通った実行
        (skipped, deployed, 7),  # 前の実行（別の実行）の記録
        (skipped, None, 7),  # 記録に実行の ID が無い
        (skipped, skipped, 8),  # 実行の入力に無い Issue
        ("sprint:000000000000:none", "sprint:000000000000:none", 7),  # 無いステートマシン
    ]:
        got = _close_check(repo, capsys, last_result, machine, state_machine, issue)
        assert (got["status"], got["cause"]["kind"]) == ("stopped", "precondition"), (machine, state_machine, issue)
