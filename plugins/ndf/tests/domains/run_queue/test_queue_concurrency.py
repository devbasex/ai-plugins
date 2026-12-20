"""`ndf supervisor --concurrency`: 回っている計画を止めずに同時に流す数の上限を変え、起動し直しの後も残し、数え方を保つ（#5997）。"""

from __future__ import annotations

import json
import os
import subprocess
import threading
from pathlib import Path
from typing import Any

import pytest
from ndf.core import places
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import concurrency, plan, shape, starts
from ndf.domains.run import record

from .test_queue_plan import MAIN, WAITING, Fake, answer


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    main = tmp_path / "main"
    main.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=main, check=True)
    monkeypatch.chdir(main)
    return main


def _launched(world: Fake) -> list[int]:
    return [c[1] for c in world.calls if c[0] == "launch"]


def _status(capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    capsys.readouterr()
    assert queue_cli.main(["--status"]) == 0
    return dict(json.loads(capsys.readouterr().out.strip().splitlines()[-1]))


def test_回っている計画の上限を上げると_休みを終えて空いた分が流れ_状態に上限と流している数が出る(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = places.prepare("ndf-queue", repo)
    world = Fake([answer(queue=[1, 2, 3, 4])], concurrency=1)
    with capsys.disabled():  # DBOS のログの出力先が、テストの後に閉じる capsys のストリームを掴まない
        plan.turn(folder, world, [str(repo)])
    looked = threading.Event()  # 使用率は、周が上限を読んだ後に読む
    monkeypatch.setattr(world, "usage", lambda: looked.set() or [])
    resting = threading.Thread(target=lambda: plan.turn(folder, world))
    resting.start()  # 1 を流していてスロットが無いので、本物の間隔（300 秒）で休む
    assert looked.wait(60)  # 前の上限を読む前に変えると、周が休まずに終わり、足すメッセージの届く周が無くなる
    with monkeypatch.context() as patch:
        patch.setattr(queue_cli.record, "stop_dbos", lambda: None)  # 同じプロセスで回している計画の DB を閉じない
        patch.setattr(queue_cli.runner, "live_runner", lambda _folder: {"pid": 1, "host": "h"})  # 別のプロセスが回している
        assert queue_cli.main(["--concurrency", "3"]) == 0
        resting.join(60)
    assert not resting.is_alive()
    assert _launched(world) == [1, 2, 3]
    record.stop_dbos()
    got = _status(capsys)
    assert (got["metrics"]["concurrency"], got["metrics"]["running"]) == (3, 3)
    assert "スロットを使っている ndf run は 3 件（上限は 3）" in got["summary"]


def test_上限を下げても流している_ndf_run_は止まらず_下回るまで新しく始めない(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1, 2, 3, 4, 5])], concurrency=3)
    state = plan.turn(tmp_path, world, [MAIN])
    concurrency.set_limit(os.environ, 2)
    for number in (1, 2):
        world.calls.clear()
        assert starts.plan_starts({**state, concurrency.LIMIT: 2}, world, False) == []  # 3 件・2 件が流れている間は始めない
        state["repos"][MAIN]["running"].remove(number)
        world.states[number] = ("done", None, None)
    state = plan.turn(tmp_path, world)
    assert world.calls == [("launch", 4)]  # 3 だけになって 1 つ空いた。止める求めは書かない
    assert (state["repos"][MAIN]["running"], state["repos"][MAIN]["queue"]) == ([3, 4], [5])


def test_変えた上限は起動し直しの引数で戻らず_省いて回し直しても残る(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = places.prepare("ndf-queue", repo)
    with monkeypatch.context() as patch:
        patch.setattr(queue_cli, "_serve", lambda *_args: 0)
        # tmux の繰り返しは、落ちた後もバージョンの更新の後も、初めの引数に --detached を付けて起動し直す
        for argv in (["--concurrency", "3"], ["--concurrency", "1"], ["--concurrency", "3", "--detached", "m.json"], []):
            assert queue_cli.main(argv) == 0
    world = Fake([answer(queue=[1, 2, 3])], concurrency=3)
    plan.turn(folder, world, [str(repo)])
    assert _launched(world) == [1]


def test_承認待ちと止まったものは数えず_代わりに次を流す(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1, 2, 3, 4, 5]), answer(queue=[3, 4, 5])], concurrency=2)
    plan.turn(tmp_path, world, [MAIN])
    world.calls.clear()
    world.states = {1: WAITING, 2: ("stopped", "check", "検査が落ちた")}
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert _launched(world) == [3, 4]
    assert ([a["issue"] for a in entry["approvals"]], [s["issue"] for s in entry["stuck"]]) == ([1], [2])


def test_直す_Issue_の続きと承認の回答は上限を超えて起動し_ほかの続きは空きを待つ() -> None:
    given = [{"issue": 4, "approved": True, "reason": None}]
    entry = {**shape.new_entry(), "running": [1, 2, 3], "again": [2, 3], "answers": given, "base_red": {"branch": "main", "issue": 2}}
    state = {**shape.initial(), "repos": {MAIN: entry}, concurrency.LIMIT: 1}
    assert starts.plan_starts(state, Fake([], concurrency=9), False) == [(MAIN, 4, "approve"), (MAIN, 2, "again")]
