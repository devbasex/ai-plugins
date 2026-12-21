"""「AI が何も変えなかった」で止まった Issue の `ndf run --status`: 閉じたら済み（`closed`）、開いている間は種類 `no_change` の止まり（#6392）。

実例は devbasex/nd-factory#752: 最後のステップの PR がマージされた後にもう一度流すと工程 `pr` で止まり、`ndf supervisor` が Issue を
閉じた後も `stopped` のまま残って、フロントが済んだ Issue への対処を人に求め続けた。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional, Sequence

import pytest
from ndf.domains.queue import world as world_mod
from ndf.domains.run import cli as run_cli
from ndf.domains.run import flow, report, stops, trackers
from ndf.domains.run.issues import fact_row
from ndf.domains.run.outside import Answer
from ndf.domains.run.spend import Spend

from .test_run import Fake, drive


class _NothingToBuild(Fake):
    """作るものが残っていない Issue の AI: 何も変えずに回答する。"""

    __test__ = False

    def ask(self, prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
        self.calls.append("ask")
        return Answer(self.summary, "題", Spend(0.5), self.unmet)


class _Tracker:
    """Issue の管理先の偽物。閉じた Issue の番号を持つ。"""

    def __init__(self) -> None:
        self.closed: set[int] = set()

    def append(self, number: int, section: str) -> None:
        pass

    def close(self, number: int, note: str) -> None:
        self.closed.add(number)

    def issue_facts(self, numbers: Sequence[int]) -> list[dict[str, Any]]:
        return [fact_row(n, "題", n in self.closed) for n in numbers]


@pytest.fixture
def tracker(monkeypatch: pytest.MonkeyPatch) -> _Tracker:
    fake = _Tracker()
    monkeypatch.setattr(trackers, "open_tracker", lambda main, hub, repo=None: fake)
    return fake


def _status(repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    monkeypatch.chdir(repo)
    capsys.readouterr()
    assert run_cli.main(["--status", "7"]) == 0
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def _stopped_without_change(repo: Path) -> None:
    data = drive(repo, _NothingToBuild(repo))
    assert (data["status"], data["step"], data["reason"]) == (flow.STOPPED, "pr", stops.NO_CHANGE)


def test_スーパーバイザーが閉じた_Issue_は止まりでなく済みとして読める(
    repo: Path, tracker: _Tracker, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _stopped_without_change(repo)
    world_mod.World(1).close(str(repo), 7, "作業は残っていない", "ステップ 1〜4 はマージ済み")
    [item] = _status(repo, monkeypatch, capsys)["items"]
    assert item["result"] == report.CLOSED_AFTER_STOP and stops.NO_CHANGE in item["reason"]


def test_人が_GitHub_で閉じた_Issue_も済みとして読める(
    repo: Path, tracker: _Tracker, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _stopped_without_change(repo)
    tracker.closed.add(7)  # 人が GitHub の画面で閉じた
    [item] = _status(repo, monkeypatch, capsys)["items"]
    assert item["result"] == report.CLOSED_AFTER_STOP


def test_判断の前の開いた_Issue_は種類_no_change_の止まりで_人の対処が必要な失敗と見分けられる(
    repo: Path, tracker: _Tracker, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _stopped_without_change(repo)
    [item] = _status(repo, monkeypatch, capsys)["items"]
    assert item["result"] == flow.STOPPED and item["stop"]["kind"] == stops.NO_CHANGE_KIND
    assert item["stop"]["kind"] not in (stops.LOGIN_MISSING, stops.USAGE_LIMIT, stops.NDF_FAULT)


def test_作るものが残って開いたままなら今までどおり止まりとして知らせる(
    repo: Path, tracker: _Tracker, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _stopped_without_change(repo)
    tracker.closed.add(8)  # ほかの Issue が閉じても変わらない
    [item] = _status(repo, monkeypatch, capsys)["items"]
    assert (item["result"], item["reason"]) == (flow.STOPPED, stops.NO_CHANGE)


def test_閉じたかを読めなければ止まりのまま出して知らせる(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _stopped_without_change(repo)

    def broken(main: Path, hub: object, repo: Optional[str] = None) -> _Tracker:
        raise OSError("つながらない")

    monkeypatch.setattr(trackers, "open_tracker", broken)
    out = _status(repo, monkeypatch, capsys)
    assert out["items"][0]["result"] == flow.STOPPED and "つながらない" in out["warnings"][0]
