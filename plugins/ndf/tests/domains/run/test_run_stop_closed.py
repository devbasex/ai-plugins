"""止まりの理由によらず、止まった後に閉じた Issue の `ndf run --status` は済み（`closed_after_stop`）で出る（#6671）。

実例は devbasex/nd-factory#1149（工程 `deploy` で止まり、PR はマージ済み）と #1266・#1453（工程 `build` で AI が進められないと
返して止まった）: Issue が閉じた後も `stopped` のまま残り、フロントが済んだ作業への対処を人に求め続けた。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping, Optional

import pytest
from ndf.domains.run import cli as run_cli
from ndf.domains.run import flow, report, steps, trackers
from ndf.domains.run.flow import Job
from ndf.domains.run.outside import Failed

from .test_run import Fake
from .test_run_no_change_closed import _Tracker

_BUILD_BLOCKED = "AI が進められないと返した: 情報が足りない"
_DEPLOY_FAILED = "#70 は main へマージしたが、デプロイを確かめられない: StrategyError"


def _failing(reason: str):
    def action(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
        raise Failed(reason)

    return action


# 工程の id → 工程の実装の名前（工程の定義 prototype の `run`）
_RUN = {"build": "ai", "deploy": "deploy"}


def _stop_at(repo: Path, step: str, reason: str) -> None:
    """Issue #7 を工程 `step` で理由 `reason` で止める。"""
    folder = repo / ".ndf/run"
    folder.mkdir(exist_ok=True)
    job = Job.open(7, folder, repo, Fake(repo))
    flow.drive(job, flow.load("prototype"), {**steps.ACTIONS, _RUN[step]: _failing(reason)})
    assert (job.data["status"], job.data["step"]) == (flow.STOPPED, step)


def _status(repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], closed: set[int]) -> dict[str, Any]:
    """`closed` の Issue が閉じた管理先から読む `ndf run --status 7` の結果。"""
    fake = _Tracker()
    fake.closed |= closed
    monkeypatch.setattr(trackers, "open_tracker", lambda main, hub, repo=None: fake)
    monkeypatch.chdir(repo)
    capsys.readouterr()
    assert run_cli.main(["--status", "7"]) == 0
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


@pytest.mark.parametrize(("step", "reason"), [("build", _BUILD_BLOCKED), ("deploy", _DEPLOY_FAILED)])
def test_止まりの理由によらず閉じた_Issue_は済みで前の停止理由を残す(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], step: str, reason: str
) -> None:
    _stop_at(repo, step, reason)
    [item] = _status(repo, monkeypatch, capsys, {7})["items"]
    assert item["result"] == report.CLOSED_AFTER_STOP and reason in item["reason"]


def test_マージ済みで止まった_Issue_は閉じた後の理由で片付けの残りが分かる(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _stop_at(repo, "deploy", _DEPLOY_FAILED)
    [item] = _status(repo, monkeypatch, capsys, {7})["items"]
    assert item["merged"] is True
    assert all(word in item["reason"] for word in ("作業場所", "ブランチ", "ロックのラベル"))


def test_マージの前に止まった_Issue_は閉じても片付けの残りを書かない(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _stop_at(repo, "build", _BUILD_BLOCKED)
    [item] = _status(repo, monkeypatch, capsys, {7})["items"]
    assert item["merged"] is False and "ロックのラベル" not in item["reason"]


@pytest.mark.parametrize(("step", "reason"), [("build", _BUILD_BLOCKED), ("deploy", _DEPLOY_FAILED)])
def test_開いている_Issue_の止まりは止まりのまま出る(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], step: str, reason: str
) -> None:
    _stop_at(repo, step, reason)
    [item] = _status(repo, monkeypatch, capsys, {8})["items"]  # ほかの Issue が閉じても変わらない
    assert (item["result"], item["reason"]) == (flow.STOPPED, reason)


def test_閉じたかを読めなければ_build_の止まりも止まりのまま出して知らせる(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _stop_at(repo, "build", _BUILD_BLOCKED)

    def broken(main: Path, hub: object, repo: Optional[str] = None) -> _Tracker:
        raise OSError("つながらない")

    monkeypatch.setattr(trackers, "open_tracker", broken)
    monkeypatch.chdir(repo)
    capsys.readouterr()
    assert run_cli.main(["--status", "7"]) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out["items"][0]["result"] == flow.STOPPED and "つながらない" in out["warnings"][0]
