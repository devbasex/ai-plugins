"""`ndf check` の CPU の割り当て（#8210）: テスト・静的解析と同じ上限で順番を待ち、`ndf test-slot run` の中では重ねて取らない。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ndf.checks import run
from ndf.contracts import causes
from ndf.testing import command, limits, machine, records, slots


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """4 コア（上限 2）のマシンのスロットの保存先。待たずに 1 度だけ取りに行く。"""
    for name in (slots.HELD_ENV, slots.CI_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(slots.SLOTS_DIR_ENV, str(tmp_path / "slots"))
    monkeypatch.setattr(machine, "cpu_count", lambda: 4)
    monkeypatch.setattr(limits, "load_limits", lambda cwd, **_: limits.Limits(1, 1, 0))
    monkeypatch.setattr(run, "select", lambda *_args: [])  # 規則は当てない
    monkeypatch.chdir(tmp_path)
    return tmp_path / "slots"


def _gate(text: str, cwd: Path):
    return slots.gate(text, cwd, options=slots.GateOptions(kind="lint"))


def test_check_waits_while_the_other_checks_use_every_cpu(folder, tmp_path, capsys):
    with _gate("lint a", tmp_path), _gate("lint b", tmp_path):
        assert run.main([]) == causes.exit_code("wait_timeout")
        assert json.loads(capsys.readouterr().out.splitlines()[-1])["cause"]["kind"] == "wait_timeout"
    assert run.main([]) == 0


def test_running_check_is_counted_in_the_same_limit_and_recorded(folder, tmp_path, monkeypatch):
    used = []

    def at_work(*_args):
        with _gate("lint a", tmp_path):  # 上限の 2 のうち、残りは 1
            used.append(sum(json.loads(path.read_text())["cpus"] for path in folder.glob("slot-*.json")))
            with pytest.raises(slots.Stopped), _gate("lint b", tmp_path):
                pass
        return []

    monkeypatch.setattr(run, "select", at_work)
    assert run.main([]) == 0
    assert used == [2]
    row = records.read_events(folder)[-1]
    assert (row["kind"], row["suites"], row["cpus"], row["limit"]) == ("lint", ["ndf check"], 1, 2)
    assert row["cpu_seconds"] >= 0 and row["ran_seconds"] >= 0


def test_check_inside_a_slot_takes_no_second_one(folder, tmp_path, monkeypatch, capsys):
    # 包んだ側で上限いっぱいでも、中の `ndf check` は待たずに終わりまで流れ、記録は包んだ側の 1 行だけになる
    def child(_command, held, *_args):
        with monkeypatch.context() as inner:  # 子のプロセスに渡る環境
            for name, value in held.env.items():
                inner.setenv(name, value)
            return run.main([])

    monkeypatch.setattr(command, "_run_child", child)
    with _gate("lint a", tmp_path):
        assert command.main(["run", "--", "ndf check"]) == 0
        assert json.loads(capsys.readouterr().out.splitlines()[-1])["status"] == "ok"
        assert [row["kind"] for row in records.read_events(folder)] == ["direct"]


def test_check_runs_when_the_slot_setting_is_broken(folder, monkeypatch):
    def broken(cwd, **_):
        raise limits.SlotConfigError("設定が読めない", ["x"])

    monkeypatch.setattr(limits, "load_limits", broken)
    assert run.main([]) == 0
