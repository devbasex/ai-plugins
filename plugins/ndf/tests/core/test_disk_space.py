"""空きの確認（`ndf.core.disk_space`）の単体テスト（#5008 の受け入れ条件 16・17）。

`shutil.disk_usage` と `os.stat`（モジュールの `_stat`）を差し替え、空きの量と下限の上下を確かめる。
"""

from __future__ import annotations

import json
import time
from collections import namedtuple
from pathlib import Path
from types import SimpleNamespace

import pytest

from ndf.contracts import limits
from ndf.core import disk_space

GIB = 2**30
Usage = namedtuple("Usage", "total used free")


@pytest.fixture
def settings(tmp_path, monkeypatch):
    """`.ndf/worktree.json` の位置を一時ディレクトリへ向け、中身を書く関数を返す（None なら書かない）。"""
    path = tmp_path / "main" / ".ndf" / "worktree.json"
    monkeypatch.setattr(disk_space.places, "settings_path", lambda row, cwd: path)

    def write(body):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body if isinstance(body, str) else json.dumps(body), encoding="utf-8")

    return write


@pytest.fixture
def fs(monkeypatch):
    """偽のファイルシステム。`devices` はパス → 装置番号（無ければ FileNotFoundError）、`usage` は装置番号 → 使用量。"""
    fake = SimpleNamespace(devices={}, usage={}, denied=set(), calls=[])

    def stat(path):
        path = Path(path)
        if path in fake.denied:
            raise PermissionError(13, "Permission denied", str(path))
        if path not in fake.devices:
            raise FileNotFoundError(2, "No such file or directory", str(path))
        return SimpleNamespace(st_dev=fake.devices[path])

    def usage(path):
        fake.calls.append(Path(path))
        dev = fake.devices[Path(path)]
        if isinstance(fake.usage[dev], Exception):
            raise fake.usage[dev]
        return fake.usage[dev]

    monkeypatch.setattr(disk_space, "_stat", stat)
    monkeypatch.setattr(disk_space.shutil, "disk_usage", usage)
    return fake


def _gib(n: float) -> int:
    return int(n * GIB)


# --- floor_gib ---


@pytest.mark.parametrize(
    ("total", "expected"),
    [
        (290 * 10**9, 20.0),  # 2026-11-30 の 290 GB のボリューム: 10% の 27 GiB を最大の 20 GiB へ下げる
        (_gib(50), 5.0),  # 10% が最小の 5 GiB ちょうど
        (_gib(200), 20.0),  # 10% が最大の 20 GiB ちょうど
        (_gib(10), 5.0),  # 10% の 1 GiB を最小へ上げる
        (10**12, 20.0),  # 1 TB は最大へ下げる
        (_gib(120), 12.0),  # 最小と最大の間はそのまま 10%
    ],
)
def test_floor_gib_default_is_ratio_clamped(total, expected):
    assert disk_space.floor_gib(total, None) == pytest.approx(expected)


def test_floor_gib_uses_configured_value():
    assert disk_space.floor_gib(290 * 10**9, 8) == 8


def test_floor_gib_missing_limit_raises(monkeypatch):
    monkeypatch.setattr(limits, "policy", lambda name: limits.Policy(name=name, summary="s", ratio=0.1, min_gib=5))
    with pytest.raises(limits.LimitsError):
        disk_space.floor_gib(_gib(100), None)


# --- configured_floor / worktree_setting ---


def test_configured_floor_absent_file_and_key(settings, tmp_path):
    assert disk_space.configured_floor(tmp_path) is None
    settings({"version": 1})
    assert disk_space.configured_floor(tmp_path) is None
    settings({"version": 1, "disk": {}})
    assert disk_space.configured_floor(tmp_path) is None


@pytest.mark.parametrize("value", [0, 8, 2.5])
def test_configured_floor_returns_number(settings, tmp_path, value):
    settings({"version": 1, "disk": {"free_floor_gib": value}})
    assert disk_space.configured_floor(tmp_path) == value


@pytest.mark.parametrize(
    "body",
    [
        {"version": 1, "disk": {"free_floor_gib": "10"}},  # 数でない
        {"version": 1, "disk": {"free_floor_gib": -1}},  # 負である
        {"version": 1, "disk": {"free_floor_gib": True}},  # 真偽値は数として受けない
        {"version": 1, "disk": "10"},  # disk が object でない
        {"version": 1, "disk": {"free_floor": 10}},  # 知らないキー
        "{not json",  # JSON の誤り
    ],
)
def test_configured_floor_invalid_raises_without_default(settings, tmp_path, body):
    settings(body)
    with pytest.raises(disk_space.FloorInvalid) as info:
        disk_space.configured_floor(tmp_path)
    assert "worktree.json" in str(info.value)


@pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity"])
def test_configured_floor_rejects_non_finite(settings, tmp_path, token):
    settings('{"version": 1, "disk": {"free_floor_gib": %s}}' % token)
    with pytest.raises(disk_space.FloorInvalid):
        disk_space.configured_floor(tmp_path)


@pytest.mark.parametrize("disk", ['"ghp_SECRETVALUE"', '{"free_floor_gib": "ghp_SECRETVALUE"}', '{"ghp_SECRETVALUE": 1}'])
def test_floor_invalid_hides_input(settings, tmp_path, disk):
    """誤って貼った値・知らないキーを誤りの文に載せない。"""
    settings('{"version": 1, "disk": %s}' % disk)
    with pytest.raises(disk_space.FloorInvalid) as info:
        disk_space.configured_floor(tmp_path)
    assert "SECRETVALUE" not in str(info.value)


@pytest.mark.parametrize(
    ("body", "kind"),
    [
        ('{"version": 1, "ghp_SECRETVALUE": 1, "ghp_SECRETVALUE": 2}', "同じキーが 2 つある"),
        ('{"version": 1, "disk": ghp_SECRETVALUE}', "JSON として壊れている"),
    ],
)
def test_unreadable_setting_names_place_and_kind_only(settings, tmp_path, body, kind):
    """JSON を読む段階の誤りも、ファイルの場所と誤りの種類だけを示し、キーの名前と値を出さない。"""
    settings(body)
    with pytest.raises(disk_space.FloorInvalid) as info:
        disk_space.configured_floor(tmp_path)
    assert kind in str(info.value) and "worktree.json" in str(info.value)
    assert "SECRETVALUE" not in str(info.value)


def test_worktree_setting_validates_named_def(settings, tmp_path):
    settings({"version": 1, "disk": {"free_floor_gib": 3}})
    assert disk_space.worktree_setting(tmp_path, ("disk",), "disk") == {"free_floor_gib": 3}
    settings({"version": 1, "disk": []})
    with pytest.raises(disk_space.FloorInvalid) as info:
        disk_space.worktree_setting(tmp_path, ("disk", "free_floor_gib"), "disk")
    assert "disk" in str(info.value)


# --- check ---


def test_check_two_filesystems(settings, fs, tmp_path):
    fs.devices.update({Path("/work/.worktrees"): 1, Path("/state"): 2})
    fs.usage.update({1: Usage(_gib(290), 0, _gib(4.2)), 2: Usage(_gib(100), 0, _gib(50))})
    got = disk_space.check([Path("/work/.worktrees"), Path("/state")], tmp_path)
    assert [(r.path, r.low) for r in got.readings] == [(Path("/work/.worktrees"), True), (Path("/state"), False)]
    assert got.low == (got.readings[0],)
    assert got.unreadable == ()


def test_check_same_filesystem_reads_once(settings, fs, tmp_path):
    fs.devices.update({Path("/work/.worktrees"): 1, Path("/work/.ndf/var/state"): 1})
    fs.usage[1] = Usage(_gib(290), 0, _gib(100))
    got = disk_space.check([Path("/work/.worktrees"), None, Path("/work/.ndf/var/state")], tmp_path)
    assert [r.path for r in got.readings] == [Path("/work/.worktrees")]
    assert fs.calls == [Path("/work/.worktrees")]


def test_check_free_equal_to_floor_is_not_low(settings, fs, tmp_path):
    settings({"version": 1, "disk": {"free_floor_gib": 8}})
    fs.devices[Path("/work")] = 1
    fs.usage[1] = Usage(_gib(290), 0, _gib(8))
    got = disk_space.check([Path("/work")], tmp_path)
    assert got.readings[0].floor_gib == 8
    assert got.low == ()


def test_check_configured_floor_changes_verdict(settings, fs, tmp_path):
    """受け入れ条件 16: 設定で下限を変えられ、書かないときは既定の値が当たる。"""
    fs.devices[Path("/work")] = 1
    fs.usage[1] = Usage(_gib(290), 0, _gib(10))
    assert disk_space.check([Path("/work")], tmp_path).readings[0].floor_gib == 20
    assert disk_space.check([Path("/work")], tmp_path).low
    settings({"version": 1, "disk": {"free_floor_gib": 5}})
    assert disk_space.check([Path("/work")], tmp_path).low == ()


def test_check_floor_zero_reads_nothing(settings, fs, tmp_path):
    settings({"version": 1, "disk": {"free_floor_gib": 0}})
    got = disk_space.check([Path("/work")], tmp_path)
    assert got == disk_space.Checked((), ())
    assert fs.calls == []


def test_check_invalid_floor_raises(settings, fs, tmp_path):
    """受け入れ条件 17: 正しくない値は既定の値へ置き換えずに止める。"""
    settings({"version": 1, "disk": {"free_floor_gib": -3}})
    fs.devices[Path("/work")] = 1
    fs.usage[1] = Usage(_gib(290), 0, _gib(100))
    with pytest.raises(disk_space.FloorInvalid):
        disk_space.check([Path("/work")], tmp_path)
    assert fs.calls == []


def test_check_missing_dir_reads_nearest_parent(settings, fs, tmp_path):
    fs.devices[Path("/work")] = 1
    fs.usage[1] = Usage(_gib(290), 0, _gib(100))
    got = disk_space.check([Path("/work/.worktrees/new/child")], tmp_path)
    assert [r.path for r in got.readings] == [Path("/work/.worktrees/new/child")]
    assert fs.calls == [Path("/work")]


def test_check_unreadable(settings, fs, tmp_path):
    fs.denied.add(Path("/secret"))
    fs.devices[Path("/broken")] = 3
    fs.usage[3] = PermissionError(13, "Permission denied")
    got = disk_space.check([Path("/secret"), Path("/nowhere/at/all"), Path("/broken")], tmp_path)
    assert got.readings == ()
    assert [p for p, _ in got.unreadable] == [Path("/secret"), Path("/nowhere/at/all"), Path("/broken")]
    assert all(reason for _, reason in got.unreadable)


def test_check_performance(settings, tmp_path):
    """非機能の性能: 3 つのディレクトリの確認が 1 回 0.1 秒以内（実のファイルシステムで 100 回）。"""
    dirs = [tmp_path / "a", tmp_path / "b" / "missing", tmp_path]
    dirs[0].mkdir()
    disk_space.check(dirs, tmp_path)
    start = time.perf_counter()
    for _ in range(100):
        disk_space.check(dirs, tmp_path)
    assert (time.perf_counter() - start) / 100 < 0.1


# --- db_dir ---


def test_db_dir_default(monkeypatch, tmp_path):
    seen = []

    def resolve(name, cwd, env=None, *, migrate=True):
        seen.append(migrate)
        return tmp_path / name

    monkeypatch.setattr(disk_space.places, "resolve", resolve)
    assert disk_space.db_dir(tmp_path, {}) == (tmp_path / disk_space.places.STATE).resolve()
    assert seen == [False]  # 保存先を求めるだけで、前のバージョンの記録を移さない


def test_db_dir_default_follows_symlinked_db_file(monkeypatch, tmp_path):
    """環境変数が無くても、既定の progress.sqlite の実ファイルの親を確かめる。"""
    real = tmp_path / "other" / "progress.sqlite"
    real.parent.mkdir()
    real.touch()
    state = tmp_path / "state"
    state.mkdir()
    (state / "progress.sqlite").symlink_to(real)
    monkeypatch.setattr(disk_space.places, "resolve", lambda name, cwd, env=None, *, migrate=True: state)
    assert disk_space.db_dir(tmp_path, {}) == real.parent.resolve()


@pytest.mark.parametrize("scheme", ["sqlite", "sqlite+pysqlite"])
def test_db_dir_sqlite_url(tmp_path, scheme):
    assert disk_space.db_dir(tmp_path, {"NDF_PROGRESS_DB": f"{scheme}:////var/db/progress.sqlite"}) == Path("/var/db")


def test_db_dir_follows_symlinked_db_file(tmp_path):
    """接続と同じく DB の実ファイルの親を確かめる。"""
    real = tmp_path / "other" / "progress.sqlite"
    real.parent.mkdir()
    real.touch()
    (tmp_path / "link").mkdir()
    (tmp_path / "link" / "progress.sqlite").symlink_to(real)
    got = disk_space.db_dir(tmp_path, {"NDF_PROGRESS_DB": f"sqlite:///{tmp_path}/link/progress.sqlite"})
    assert got == real.parent.resolve()


@pytest.mark.parametrize("url", ["sqlite:///:memory:", "postgresql://db:EXAMPLE_ONLY/name"])
def test_db_dir_refused_url_is_none(tmp_path, url):
    assert disk_space.db_dir(tmp_path, {"NDF_PROGRESS_DB": url}) is None


def test_db_dir_postgres_is_none(tmp_path):
    assert disk_space.db_dir(tmp_path, {"NDF_PROGRESS_DB": "postgresql://u@h/db"}) is None


# --- low_summary / disk_items ---


def test_summary_and_items():
    low = disk_space.Reading(Path("/work"), 4.23, 5.0)
    ok = disk_space.Reading(Path("/state"), 50.0, 20.0)
    text = disk_space.low_summary([low], "worktree を作らなかった")
    assert "/work" in text and "4.2 GiB" in text and "5.0 GiB" in text and "worktree を作らなかった" in text
    assert disk_space.disk_items(disk_space.Checked((low, ok), ())) == [
        {"kind": "disk", "name": "/work", "free_gib": 4.2, "floor_gib": 5.0, "result": "low"},
        {"kind": "disk", "name": "/state", "free_gib": 50.0, "floor_gib": 20.0, "result": "ok"},
    ]
