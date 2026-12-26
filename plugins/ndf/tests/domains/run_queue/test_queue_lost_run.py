"""`ndf supervisor` は、running の記録を進めるプロセスが無い（落ちた・コンテナを作り直した）`ndf run` を、見張りの時間を待たずに
止まり（`lost`）として読み、次の周で止まった工程から続きを実行する（#6151）。同じ工程で続けて落ちたら、上限の回数で止まりにする（#7330）。"""

from __future__ import annotations

import os
import socket
import subprocess
from pathlib import Path
from typing import Any

import pytest
from ndf import process_start
from ndf.core.json_files import write_json
from ndf.domains.queue import observe, plan, referee, shape, status
from ndf.domains.queue import world as world_mod
from ndf.domains.run import advance, children, flow, halt, record, report, stops
from ndf.domains.run.outside import Outside

from .test_queue_plan import LIMITS, MAIN, Fake, _entry, answer


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


@pytest.fixture(autouse=True)
def _quick_rest(monkeypatch: pytest.MonkeyPatch) -> None:
    real = plan.limits.value
    monkeypatch.setattr(plan.limits, "value", lambda name, key: 0.05 if name == plan.LIMIT else real(name, key))


def _running(issue: int, pid: int, host: str) -> dict[str, Any]:
    """工程 merge を進めている記録。最後の更新は今で、見張りの上限（`queue.stall`）には当たらない。"""
    return {
        **flow.first_record(issue), "issue": issue, "status": "running", "step": "merge", "reason": None, "times": [], "updated_at": record.now(),
        "pid": pid, "pid_start": process_start.recorded_start(pid), "host": host,
    }  # fmt: skip


def _dead_pid() -> int:
    done = subprocess.Popen(["true"])
    done.wait()
    return done.pid


def _states(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, rows: list[dict[str, Any]]) -> world_mod.World:
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_run_folder", lambda main: tmp_path)
    monkeypatch.setattr(world_mod.report, "issue_records", lambda folder, numbers: [r for r in rows if r["issue"] in numbers])
    return world


def test_プロセスの無い_running_の記録は次の周で止まりとして扱い_止まった工程から続きを実行する(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = [_running(4, _dead_pid(), socket.gethostname()), _running(5, os.getpid(), socket.gethostname())]
    real = _states(tmp_path, monkeypatch, rows)
    assert real.run_states(MAIN, [4, 5]) == {4: (report.LOST, "merge", None), 5: ("running", "merge", None)}
    world = Fake([answer(queue=[4, 5])], concurrency=5)
    plan.turn(tmp_path, world, [MAIN])
    assert [c for c in world.calls if c[0] == "launch"] == [("launch", 4), ("launch", 5)]
    world.calls.clear()
    monkeypatch.setattr(world, "run_states", real.run_states)  # 計画のプロセスが入れ替わり、記録だけが残った
    state = plan.turn(tmp_path, world)
    assert [c for c in world.calls if c[0] == "launch"] == [("launch", 4)]  # 動いている 5 は実行し直さない
    assert sorted(state["repos"][MAIN]["running"]) == [4, 5]


@pytest.fixture
def live_pid() -> Any:
    """このホストで動いている、このプロセスでないプロセスの pid。"""
    child = subprocess.Popen(["sleep", "30"])
    yield child.pid
    child.kill()
    child.wait()


def test_別のホストの記録は_同じ番号のプロセスがこのホストで動いていても落ちたとみなす(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, live_pid: int
) -> None:
    # コンテナを作り直した前のホストの記録。pid と開始時刻は、このホストで動いているプロセスのものと同じにする
    rows = [_running(4, live_pid, "daa2909ab3a8"), _running(5, _dead_pid(), "daa2909ab3a8")]
    world = _states(tmp_path, monkeypatch, rows)
    assert world.run_states(MAIN, [4, 5]) == {4: (report.LOST, "merge", None), 5: (report.LOST, "merge", None)}
    assert not any(report.busy_elsewhere(r) for r in rows)  # 同じ Issue を流し直してよい
    assert report.busy_elsewhere(_running(4, live_pid, socket.gethostname()))  # このホストの同じ記録なら動いている


def test_ほかのマシンの子の記録で始めなかった_Issue_は起動し直さず_止まりと理由が_status_に出る(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 作り直す前のコンテナの記録で、マシンの名前を固定していなかった（#6184 の 9 時間の止まり）
    rows = [_running(4, _dead_pid(), "daa2909ab3a8")]
    real = _states(tmp_path, monkeypatch, rows)
    write_json(children.issue_folder(tmp_path, 4) / f"3350648{children.SUFFIX}", {"pid": 3350648, "host": "daa2909ab3a8", "started": 0})
    world = Fake([answer(queue=[4]), answer(queue=[])], concurrency=5)  # 判断は止まりを流し直さない
    plan.turn(tmp_path, world, [MAIN])
    world.calls.clear()
    monkeypatch.setattr(world, "run_states", real.run_states)
    plan.turn(tmp_path, world)
    assert [c for c in world.calls if c[0] == "launch"] == [("launch", 4)]  # 落ちた記録なので続きを起動する
    job = flow.Job(4, tmp_path, tmp_path, Outside(tmp_path, "o/r", "Read"), flow.first_record(4))
    assert advance._stop_previous_children([job], tmp_path) == []  # 起動された ndf run は始めずに止まる
    world.calls.clear()
    state = plan.turn(tmp_path, world)  # 前は、この周で落ちた（lost）と読んで続きを起動し直していた
    assert [c for c in world.calls if c[0] == "launch"] == []
    assert [c[1] for c in world.calls if c[0] == "judge"] == [(f"出来事: #4 が止まった（stopped: {job.data['reason']}）",)]
    (stuck,) = state["repos"][MAIN]["stuck"]
    assert (stuck["issue"], stuck["state"]) == (4, flow.STOPPED) and "daa2909ab3a8" in stuck["reason"]
    monkeypatch.setattr(status.plan, "last_cycle", lambda _folder: plan.Cycle("queue-cycle-1", "SUCCESS", 1, state))
    monkeypatch.setattr(status, "stopping_runs", lambda _main, _entry: 0)
    (item,) = [i for i in status.state_result("queue", tmp_path, None)["items"] if i.get("name") == "#4"]
    assert item["result"] == "stuck" and "daa2909ab3a8" in item["reason"]


TRIES = LIMITS["same_failures"]
CAUSE = "ndf run のプロセス {} が工程 merge の途中で終わった（例外 ValueError: 壊れた）"


def _observe_started(world: Fake, entry: dict[str, Any], *state: Any) -> list[str]:
    """`state` を読む周 1 つ分。続きを待つものは、読んだ後に起動したことにする。"""
    world.states[4] = state
    happened = observe.observe_repo(world, MAIN, entry, None)
    entry["again"] = []
    return happened


def test_同じ工程で落ち続ける_ndf_run_は上限の回数まで続きを起動し_超えたら終わった理由を添えて判断へ渡す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = _states(tmp_path, monkeypatch, [_running(4, _dead_pid(), socket.gethostname())])
    stops.write(tmp_path, [4], stops.ended_note("例外 ValueError: 壊れた"), CAUSE.format(12))
    world = Fake([answer(queue=[4]), answer()])
    plan.turn(tmp_path, world, [MAIN])
    world.calls.clear()
    monkeypatch.setattr(world, "run_states", real.run_states)
    for _ in range(TRIES):
        plan.turn(tmp_path, world)
    assert world.calls == [("launch", 4)] * TRIES  # 上限までは判断を待たずに続きを起動する
    world.calls.clear()
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    ((kind, reasons),) = world.calls  # 起動せずに判断だけを回す
    assert kind == "judge" and "#4 が止まった（lost: " in reasons[0] and CAUSE.format(12) in reasons[0]
    (stuck,) = entry["stuck"]
    assert (stuck["issue"], stuck["state"], stuck["step"]) == (4, report.LOST, "merge") and CAUSE.format(12) in stuck["reason"]
    assert (entry["running"], entry[shape.LOST_RUNS]) == ([], [])


def test_工程が進むと落ちた回数を数え直し_同じ工程で続けて上限を超えるまで止まりにしない() -> None:
    world, entry = Fake([]), _entry(running=[4])
    for step in ("build", "check", "merge"):  # 合計は上限を超える
        for _ in range(TRIES):
            assert _observe_started(world, entry, report.LOST, step, None) == []
            assert _observe_started(world, entry, "running", None, None) == []  # 動いている間の読み取りでは数え直さない
    assert (entry["running"], entry["stuck"]) == ([4], [])
    assert len(_observe_started(world, entry, report.LOST, "merge", None)) == 1
    assert entry["stuck"][0]["reason"]  # 終わった理由の記録が無くても、理由は空にならない


@pytest.mark.parametrize(
    ("state", "reason"),
    [(halt.USER_STOP, halt.PAUSE_REASON), (halt.USER_STOP, halt.PAUSE_NOW_REASON), (shape.NEWER_VERSION, "新しいバージョンがある")],
)
def test_中断と新しいバージョンへの切り替えによる続きは_落ちた回数に数えない(state: str, reason: str) -> None:
    world, entry = Fake([]), _entry(running=[4])
    for _ in range(TRIES):
        assert _observe_started(world, entry, report.LOST, "merge", None) == []
        for _ in range(TRIES + 1):
            assert _observe_started(world, entry, state, "merge", reason) == []
    assert (entry["running"], entry["stuck"]) == ([4], [])
    assert len(_observe_started(world, entry, report.LOST, "merge", None)) == 1  # 間に挟まっても、落ちた回数は残る


def test_スロットを待つ間の読み直しは_落ちた回数に数えない() -> None:
    world, entry = Fake([]), _entry(running=[4])
    world.states[4] = (report.LOST, "merge", None)
    for _ in range(TRIES + 2):
        assert observe.observe_repo(world, MAIN, entry, None) == []
    assert (entry["again"], entry["stuck"]) == ([4], [])


def _fall_after_retries(world: Fake, entry: dict[str, Any], issues: list[int], pid: int) -> list[dict[str, Any]]:
    """判断が流し直した `issues` が、上限まで続きを起動しても落ち続けて止まった後の止まり。プロセスの番号は `pid` から毎回変わる。"""
    entry["running"], entry["stuck"] = list(issues), []
    for n in range(TRIES + 1):
        world.states.update({i: (report.LOST, "merge", CAUSE.format(pid + 10 * n + i)) for i in issues})
        observe.observe_repo(world, MAIN, entry, None)
        entry["again"] = []
    return list(entry["stuck"])


def test_複数の_Issue_が落ち続ける種類は_プロセスの番号が違っても同じ失敗として流すのをやめる() -> None:
    world, entry = Fake([]), _entry()
    for turn in range(TRIES):
        _fall_after_retries(world, entry, [4, 5], 100 * (turn + 1))
    assert [r["issues"] for r in entry["repeated"]] == [[4, 5]]


def test_1_つの_Issue_だけが流し直しても落ち続けると_プロセスの番号が違っても同じ止まりとしてレフェリーが数える() -> None:
    world, entry = Fake([]), _entry()
    stops_seen = [row for turn in range(TRIES) for row in _fall_after_retries(world, entry, [4], 100 * (turn + 1))]
    assert len(stops_seen) == TRIES and len({referee.stop_key(row) for row in stops_seen}) == 1
    assert entry["repeated"] == []  # 1 つの Issue だけの繰り返しは、流すのをやめる種類にしない（#7331）


def test_落ちた_Issue_が条件待ちから外れてキューに入らなければ_止まりへ戻る() -> None:
    world, entry = Fake([]), _entry(waits=[{"issue": 4}])  # 人がラベルを外し、条件待ちの Issue はもう無い
    world.states[4] = (report.LOST, "merge", CAUSE.format(12))
    observe.read_waits(world, MAIN, entry)
    assert [(s["issue"], s["state"]) for s in entry["stuck"]] == [(4, report.LOST)] and CAUSE.format(12) in entry["stuck"][0]["reason"]
