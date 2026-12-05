"""`ndf progress wait` が実装の工程の単位を読む（#5230）。

単位のどれかが conductor へ戻したら、ほかの単位が動いていても待たずに返す。上限で返るときも単位ごとの最新のステップと
経過の秒を載せる。単位の回の記録（`run.json`・結果のバックアップ・`progress.jsonl`・`steps/<ステップ>.pid.json`・`pr-number`）は
プランの実行が書く形をそのまま置き、作業が動いていることは排他を持って表す。時計は差し替え、本物の時間を待たない。
"""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest
from result_json import last_result

from ndf.contracts import result
from ndf.core import durable
from ndf.progress import command, run, store, units_flow

pytestmark = pytest.mark.usefixtures("design_gate_in_the_design_stage")

STOPPED_UNIT = "design/s1-u5215-904fd047"
RUNNING_UNIT = "design/s1-u5214-c7c27eab"


def _new(capsys) -> str:
    assert command.main(["new", "s1", "--mode", "standard", "--issues", "5230"]) == 0
    return last_result(capsys.readouterr().out)["metrics"]["machine_id"]


def _round(st, tid: str, branch: str, key: str, n: int = 1) -> Path:
    path = run.work_root(st.root, tid) / "implement" / "implement-g0" / "units" / branch / str(n)
    path.mkdir(parents=True)
    (path / "run.json").write_text(json.dumps({"key": key}), encoding="utf-8")
    return path


def _routed(path: Path, run_id: str, at: str, frm: str, to: str, cause: str) -> None:
    row = {"event": "route_chosen", "at": at, "run_id": run_id, "rule": "R03", "chooser": "script", "from": frm, "to": to, "cause": cause}
    with (path / "progress.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")


def _stopped(path: Path, key: str, step: str, kind: str, at: str) -> dict:
    """回 `path` の実行がステップ `step` で止まり、conductor へ戻した記録。結果のバックアップの `next` を返す。"""
    name = durable.run_name(key)
    nxt = result.command("plan", "next", str(path / "impl.json"), "--from", step, "--state-dir", str(path))
    done = result.stopped("plan", kind, f"ステップ {step} が {kind} で止まった", items=[{"kind": "plan", "step": step}], next=nxt)
    (path / "results").mkdir()
    (path / "results" / f"{name}.json").write_text(json.dumps({**done, "run_id": name}), encoding="utf-8")
    _routed(path, name, at, step, "conductor", kind)
    (path / "pr-number").write_text("5229\n", encoding="utf-8")
    return nxt


def _running(path: Path, step: str, started: float) -> None:
    (path / "steps").mkdir()
    (path / "steps" / f"{step}.pid.json").write_text(json.dumps({"pid": 1, "host": "h", "started": started}), encoding="utf-8")


def _wait(monkeypatch, wall: float, *args, **kwargs) -> dict:
    """時刻 `wall`（epoch 秒）で `run.wait` を打つ。"""
    monkeypatch.setattr(units_flow, "wall", lambda: wall)
    return run.wait(*args, **kwargs)


def _after_last_event(st, tid: str, seconds: float) -> tuple[str, float]:
    """ステートマシンの最後の事象の `seconds` 秒後の時刻（route_chosen の形の文字列と epoch 秒）。"""
    at = run.read(st, tid).events[-1].at + timedelta(seconds=seconds)
    return at.strftime("%Y-%m-%dT%H:%M:%SZ"), at.replace(microsecond=0).timestamp()


def test_a_unit_that_returned_to_the_conductor_ends_the_wait_while_others_run(repo, st, capsys, monkeypatch):
    tid = _new(capsys)
    at, epoch = _after_last_event(st, tid, 60)
    nxt = _stopped(_round(st, tid, STOPPED_UNIT, "k-stop"), "k-stop", "resolved", "incomplete", at)
    _running(_round(st, tid, RUNNING_UNIT, "k-run"), "ci", epoch - 100)
    slept: list[float] = []
    with store.run_lock(st, tid):
        got = _wait(monkeypatch, epoch + 30, st, tid, 3600, sleep=slept.append)
    assert slept == []
    assert got["status"] == "stopped" and got["cause"]["kind"] == "incomplete"
    assert STOPPED_UNIT in got["cause"]["detail"] and "resolved" in got["cause"]["detail"]
    assert got["next"] == nxt
    running, stopped = got["items"]  # ブランチの順
    assert stopped == {
        "kind": "unit",
        "branch": STOPPED_UNIT,
        "round": 1,
        "pr": 5229,
        "state": "stopped",
        "step": "resolved",
        "elapsed": 30.0,
        "cause": {"kind": "incomplete", "detail": "ステップ resolved が incomplete で止まった"},
        "next": nxt,
    }
    assert running == {"kind": "unit", "branch": RUNNING_UNIT, "round": 1, "pr": None, "state": "running", "step": "ci", "elapsed": 130.0}
    result.emit(got)  # 結果のコントラクトと ndf progress の結果のスキーマで確かめる（conftest の `_checked_emit`）


def test_a_stop_from_before_the_last_event_does_not_end_the_wait(repo, st, capsys, monkeypatch):
    # 前の作業で止まり、その後に工程を打ち直した単位（止まりの時刻がステートマシンの最後の事象より前）は待ちを終えない
    tid = _new(capsys)
    at, epoch = _after_last_event(st, tid, -60)
    _stopped(_round(st, tid, STOPPED_UNIT, "k-stop"), "k-stop", "resolved", "incomplete", at)
    with store.run_lock(st, tid):
        got = _wait(monkeypatch, epoch + 60, st, tid, 0)
    assert got["cause"]["kind"] == "wait_timeout" and got["next"] == result.command(run.TOOL, "wait", tid)
    assert [(u["branch"], u["state"], u["step"], u["elapsed"]) for u in got["items"]] == [(STOPPED_UNIT, "stopped", "resolved", 60.0)]
    result.emit(got)


def test_a_round_resumed_in_place_is_not_a_stop(repo, st, capsys, monkeypatch):
    # 止まった回を同じ保存先で打ち直すと run.json のキーが変わり、前の止まりの結果は今の回のものでなくなる
    tid = _new(capsys)
    at, epoch = _after_last_event(st, tid, 60)
    path = _round(st, tid, STOPPED_UNIT, "k-stop")
    _stopped(path, "k-stop", "resolved", "incomplete", at)
    (path / "run.json").write_text(json.dumps({"key": "k-again"}), encoding="utf-8")
    _running(path, "review", epoch + 10)
    with store.run_lock(st, tid):
        got = _wait(monkeypatch, epoch + 40, st, tid, 0)
    assert got["cause"]["kind"] == "wait_timeout"
    assert [(u["state"], u["step"], u["elapsed"]) for u in got["items"]] == [("running", "review", 30.0)]


def test_the_latest_round_of_each_unit_is_read(repo, st, capsys, monkeypatch):
    tid = _new(capsys)
    at, epoch = _after_last_event(st, tid, 60)
    _stopped(_round(st, tid, STOPPED_UNIT, "k-1"), "k-1", "ci", "interrupted", at)
    _running(_round(st, tid, STOPPED_UNIT, "k-2", n=2), "push", epoch)
    with store.run_lock(st, tid):
        got = _wait(monkeypatch, epoch + 5, st, tid, 0)
    assert got["cause"]["kind"] == "wait_timeout"
    assert [(u["round"], u["state"], u["step"], u["elapsed"]) for u in got["items"]] == [(2, "running", "push", 5.0)]
    result.emit(got)  # 結果のコントラクトと ndf progress の結果のスキーマで確かめる（conftest の `_checked_emit`）
