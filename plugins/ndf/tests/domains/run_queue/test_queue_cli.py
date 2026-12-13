"""`ndf queue` のコマンド: 状態を JSON で読み、要望を回っている計画へ届け、中断を求めると状態が中断済みになる（#5880）。"""

from __future__ import annotations

import json
import subprocess
import threading
from pathlib import Path
from typing import Any

import pytest
from ndf.core import places
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import plan
from ndf.domains.run import record

from .test_queue_plan import Fake, answer


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    main = tmp_path / "main"
    main.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=main, check=True)
    monkeypatch.chdir(main)
    return main


def _last(capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def test_要望は休んでいる計画へ届いて次の判断で反映され_中断を求めると状態が中断済みになる(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert queue_cli.main(["--status"]) == 0
    first = _last(capsys)
    assert (first["status"], first["metrics"]["state"], first["items"]) == ("ok", "running", [])
    folder = places.prepare("ndf-queue", repo)
    world = Fake([answer(queue=[1]), answer(queue=[3, 1])], concurrency=0)  # 流すスロットが無いので、要望が来るまで休む
    with capsys.disabled():  # DBOS のログの出力先が、テストの後に閉じる capsys のストリームを掴まない
        plan.turn(folder, world, [str(repo)])
    world.calls.clear()
    done: list[dict[str, Any]] = []
    resting = threading.Thread(target=lambda: done.append(plan.turn(folder, world)))
    resting.start()
    monkeypatch.setattr(queue_cli.record, "stop_dbos", lambda: None)  # 同じプロセスで回している計画の DB を閉じない
    assert queue_cli.main(["--ask", "#3 を先に"]) == 0
    assert _last(capsys)["status"] == "ok"
    resting.join(60)
    assert world.calls == [("judge", ("出来事: 人の要望: #3 を先に",))]
    assert done[0]["repos"][str(repo)]["queue"] == [3, 1]
    record.stop_dbos()
    assert queue_cli.main(["--pause", "--within", "60"]) == 0
    assert queue_cli.main(["--status"]) == 0
    state = _last(capsys)
    assert state["metrics"]["state"] == "paused"  # 流している ndf run が無いので、すぐに中断済み
    assert [(i["name"], i["result"]) for i in state["items"]] == [("#3", "queued"), ("#1", "queued")]
    assert state["metrics"]["judgments"][-1]["reasons"] == ["出来事: 人の要望: #3 を先に"]  # 判断と根拠が記録から読める
