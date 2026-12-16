"""`ndf supervisor` が流した `ndf run` の、NDF の新しいバージョンのための止まり: 失敗として数えず、新しいバージョンで起動し直して
止まった工程から続ける（#5966）。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.contracts import exit_codes
from ndf.core import places
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import plan, shape
from ndf.domains.queue import world as world_mod
from ndf.domains.run import detach, flow, halt, record, upgrade

from .test_queue_plan import MAIN, Fake, answer

REASON = "NDF の新しいバージョン 12.2.6 がある（動いているのは 12.2.5）。新しいバージョンで起動し直して続ける"
MOVED = {"from": "12.2.5", "to": "12.2.6", "entrypoint": "/x/12.2.6/bin/ndf"}


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


class Versioned(Fake):
    """`moved` は、このプロセスと同じバージョンの `ndf run` が新しいバージョンのために止まったときの値。"""

    moved: Optional[dict[str, Any]] = None

    def newer_version(self, main: str, numbers: Any) -> Optional[dict[str, Any]]:
        return self.moved


def test_どの工程の止まりでも周を終え_起動し直した後に判断も起票もせず止まった_Issue_を続ける(tmp_path: Path) -> None:
    world = Versioned([answer(queue=[1, 2, 3])], concurrency=3)
    plan.turn(tmp_path, world, [MAIN])
    world.calls.clear()
    world.states = {n: (shape.NEWER_VERSION, step, REASON) for n, step in ((1, "prepare"), (2, "check"), (3, "merge"))}
    world.moved = MOVED
    state = plan.turn(tmp_path, world)
    assert state["newer_version"] == MOVED
    assert world.calls == []  # 同じバージョンのまま流し直さない
    world.moved = None  # 新しいバージョンの ndf supervisor が続ける
    state = plan.turn(tmp_path, world)
    assert world.calls == [("launch", 1), ("launch", 2), ("launch", 3)]
    entry = state["repos"][MAIN]
    assert state["newer_version"] is None
    assert (entry["running"], entry["stuck"], entry["failures"], entry["repeated"]) == ([1, 2, 3], [], {}, [])


def test_前のバージョンが同じ失敗として数えた止まりを計画から外し_止めていた_Issue_を流す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = {"kind": "check: 落ちた", "step": "check", "reason": "落ちた", "issues": [9], "version": upgrade.OWN_VERSION}
    entry = {
        **shape.new_entry(),
        "last": {"commit": "c1", "at": record.now()},
        "queue": [4],
        "stuck": [{"issue": 5, "state": "stopped", "step": "docs", "reason": REASON}, {"issue": 9, "state": "stopped", "reason": "落ちた"}],
        "failures": {f"docs: {REASON}": [5], "check: 別": [8]},
        "repeated": [{"kind": f"prepare: {REASON}", "step": "prepare", "reason": REASON, "issues": [6, 7], "cause": 900}, other],
    }
    old = {**shape.initial(), "repos": {MAIN: entry}}
    real = plan.last_cycle
    monkeypatch.setattr(plan, "last_cycle", lambda folder: real(folder) or plan.Cycle("queue-cycle-1", "SUCCESS", 1, old))
    world = Versioned([], concurrency=2)
    monkeypatch.setattr(world, "blocked", lambda main: [7])
    got = plan.turn(tmp_path, world)["repos"][MAIN]
    assert world.calls == [("launch", 5), ("launch", 6)]
    assert got["queue"] == [7, 4]  # 7 は blocked by が閉じるまで待つ
    assert (got["repeated"], got["failures"]) == ([other], {"check: 別": [8]})
    assert [s["issue"] for s in got["stuck"]] == [9]


def test_記録の起動し直しの値は自分と同じバージョンの止まりだけを返す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data = {
        **flow.first_record(4), "issue": 4, "status": "stopped", "step": "docs", "reason": REASON, "times": [], "relaunch": MOVED,
    }  # fmt: skip
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_run_folder", lambda main: tmp_path)
    monkeypatch.setattr(world_mod.report, "issue_records", lambda folder, numbers: [data])
    assert world.run_states(MAIN, [4]) == {4: (shape.NEWER_VERSION, "docs", REASON)}
    monkeypatch.setattr(world_mod.upgrade, "OWN_VERSION", "12.2.5")
    assert world.newer_version(MAIN, [4]) == MOVED
    monkeypatch.setattr(world_mod.upgrade, "OWN_VERSION", "12.2.6")
    assert world.newer_version(MAIN, [4]) is None  # もう起動し直した


@pytest.mark.parametrize(
    ("usable", "detached", "kind", "why"),
    [
        (True, True, "relaunch", "起動し直して続ける"),
        (True, False, "relaunch", "自分では起動し直さない"),
        (False, True, "precondition", "実行できないので起動し直せない"),
    ],
)
def test_新しいバージョンへ渡して終わり_渡せなければ理由を返して止まる(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], usable: bool, detached: bool, kind: str, why: str
) -> None:
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    entry = tmp_path / "ndf-new"
    if usable:
        entry.write_text("#!/bin/sh\n")
        entry.chmod(0o755)
    moved = {**MOVED, "entrypoint": str(entry)}
    turns: list[Any] = [{"newer_version": None}, {"newer_version": moved}]
    monkeypatch.setattr(queue_cli.plan, "turn", lambda *_args: turns.pop(0))
    mark = tmp_path / "mark.json"
    code = queue_cli.main(["--detached", str(mark)] if detached else [])
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert (code, out["cause"]["kind"], out["metrics"]["newer_version"]) == (exit_codes.code_of(kind), kind, moved)
    assert why in out["summary"]
    handed = Path(f"{mark}{detach.NEXT}")
    assert (handed.read_text() if handed.exists() else None) == (str(entry) if usable and detached else None)
    assert not (places.prepare("ndf-queue", tmp_path) / queue_cli.runner.RUNNER).exists()


def test_起動し直せずに止まった計画は状態に理由が出る(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    state = {**shape.initial(), "newer_version": MOVED}
    monkeypatch.setattr(queue_cli.plan, "last_cycle", lambda _folder: plan.Cycle("queue-cycle-3", "SUCCESS", 3, state))
    assert queue_cli.main(["--status"]) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out["metrics"]["newer_version"] == MOVED and "12.2.6 で起動し直すために止まっている" in out["summary"]


def test_止まりの記録の種類から_必須のチェックが現れない止まりを見分ける(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data = {**flow.first_record(4), "issue": 4, "status": "stopped", "step": "merge", "reason": "現れない", "times": []}
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_run_folder", lambda main: tmp_path)
    monkeypatch.setattr(world_mod.report, "issue_records", lambda folder, numbers: [data])
    assert world.run_states(MAIN, [4]) == {4: ("stopped", "merge", "現れない")}
    world_mod.stops.write(tmp_path, [4], world_mod.stops.missing_note(["e2e"]), "現れない")
    assert world.run_states(MAIN, [4]) == {4: (shape.CHECK_MISSING, "merge", "現れない")}


@pytest.mark.parametrize(
    ("status", "reason", "extra", "error"),
    [
        ("stopped", "KeyError: 'a'", {}, KeyError("a")),
        ("stopped", "OSError: 届かない", {}, OSError("届かない")),  # 一時的な失敗・利用先の失敗
        ("stopped_by_user", halt.REASON, {}, None),
        ("stopped", REASON, {"relaunch": MOVED}, None),
        ("stopped_by_user", halt.REASON, {}, KeyError("a")),  # 前の止まりの記録が残っていても、今の止まりの原因とみなさない
    ],
)
def test_NDF_のコードの誤りで止まった記録だけを_NDF_の不具合の根拠にする(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: str, reason: str, extra: dict[str, Any], error: Any
) -> None:
    data = {**flow.first_record(4), "issue": 4, "status": status, "step": "merge", "reason": reason, "times": [], **extra}
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_run_folder", lambda main: tmp_path)
    monkeypatch.setattr(world_mod.report, "issue_records", lambda folder, numbers: [data])
    if error is not None:
        job = flow.Job(4, tmp_path, tmp_path, None, {**flow.first_record(4), "step": "merge"})  # type: ignore[arg-type]

        def broken() -> None:
            raise error

        with pytest.raises(flow.Failed) as failed:
            flow._step(job, "merge", broken)
        flow._record_stop(job, failed.value)
    got = world.ndf_fault(MAIN, 4)
    if (status, reason) != ("stopped", "KeyError: 'a'"):
        assert got is None
        return
    assert got is not None and (got["kind"], got["error"]) == ("ndf_fault", "KeyError")
    assert got["where"].startswith("ndf.domains.run.")
