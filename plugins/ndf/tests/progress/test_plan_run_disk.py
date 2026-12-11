"""行を始めるレーンの起動は、空きが下限を下回れば待たせる（#5008 の Task 8。受け入れ条件 11・12・14・15・17）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from ndf.core import disk_space, places
from ndf.progress.plan import run


def _readings(*free_floor):
    return disk_space.Checked(tuple(disk_space.Reading(Path(f"/d{i}"), f, fl) for i, (f, fl) in enumerate(free_floor)), ())


@pytest.fixture
def disk(monkeypatch, tmp_path):
    """`disk_space.check` と保存先の解決を偽にし、確かめたディレクトリを `asked` に残す（git を起動しない）。"""
    monkeypatch.setattr(places, "resolve", lambda name, cwd, *a, **k: tmp_path / name)
    state = {"result": _readings((50.0, 10.0)), "asked": []}

    def check(dirs, cwd):
        state["asked"].append(list(dirs))
        if isinstance(state["result"], Exception):
            raise state["result"]
        return state["result"]

    monkeypatch.setattr(disk_space, "check", check)
    return state


def test_5008_a_start_of_a_row_is_not_launched_while_the_disk_is_below_the_floor(lane_launch, disk, tmp_path):
    launch_with, seen, _ = lane_launch
    disk["result"] = _readings((50.0, 10.0), (2.0, 10.0))
    got = launch_with(3, how={})
    assert got["ok"] is False and got["waiting"]["reason"] == "disk" and seen["replace"] == []
    assert [d["free_gib"] for d in got["waiting"]["disks"]] == [2.0] and "2.0 GiB" in got["detail"]
    # 確かめたのは worktree の保存先と、記録済みの URL の SQLite ファイルの親（受け入れ条件 12）
    assert disk["asked"] == [[tmp_path / "worktrees", (tmp_path / "db").resolve()]]


def test_5008_a_start_of_a_row_is_launched_as_now_when_the_disk_is_above_the_floor(lane_launch, disk):
    launch_with, seen, _ = lane_launch
    assert launch_with(3, {"ok": True, "detail": "起動した"}, how={})["ok"] and len(seen["replace"]) == 1


def test_5008_a_continuing_start_is_launched_without_checking_the_disk(lane_launch, disk):
    launch_with, seen, _ = lane_launch
    disk["result"] = _readings((1.0, 10.0))
    assert launch_with(3, {"ok": True, "detail": "起動した"})["ok"] and disk["asked"] == [] and len(seen["replace"]) == 1


def test_5008_a_floor_setting_that_is_wrong_stops_the_start_for_good(lane_launch, disk):
    launch_with, seen, _ = lane_launch
    disk["result"] = disk_space.FloorInvalid("設定の下限が正しくない")
    got = launch_with(3, how={})
    assert got == {"ok": False, "final": True, "detail": "設定の下限が正しくない"} and seen["replace"] == []


def test_5008_an_unreadable_directory_is_logged_and_the_start_goes_on(lane_launch, disk, tmp_path):
    launch_with, seen, _ = lane_launch
    disk["result"] = disk_space.Checked((), ((Path("/gone"), "権限が無い"),))
    assert launch_with(3, {"ok": True, "detail": "起動した"}, how={})["ok"] and len(seen["replace"]) == 1
    log = run.record_dir(tmp_path, "p6") / run.RUN_LOG
    assert "/gone" in log.read_text(encoding="utf-8") and "起動する" in log.read_text(encoding="utf-8")
