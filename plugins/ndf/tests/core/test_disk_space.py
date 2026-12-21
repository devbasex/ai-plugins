"""ディスクの空きの確認（`ndf.core.disk_space`。#5008）を確かめる。`disk_space.disk_usage` と `os.stat` を差し替える。"""

from __future__ import annotations

import json
import os
import time
from collections import namedtuple
from pathlib import Path

import git_sandbox
import pytest

from ndf.contracts import limits
from ndf.core import disk_space, places, settings

GIB = 2**30
Usage = namedtuple("Usage", "total used free")


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    places.forget()
    yield
    places.forget()


@pytest.fixture
def repo(tmp_path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    git_sandbox.sh(path, "init", "-q", "-b", "main")
    git_sandbox.sh(path, "commit", "-q", "--allow-empty", "-m", "init")
    return path.resolve()


def _settings(repo: Path, body: object) -> None:
    target = repo / ".ndf" / "worktree.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(body if isinstance(body, str) else json.dumps(body), encoding="utf-8")


def _usage(monkeypatch, free_gib: float, total_gib: float = 290, devs: dict[str, int] | None = None) -> list[str]:
    """`disk_space.disk_usage` を差し替え、呼ばれたパスを返す並びを返す。`devs` はパスの接頭辞 → st_dev。"""
    calls: list[str] = []

    def usage(path):
        calls.append(str(path))
        return Usage(int(total_gib * GIB), 0, int(free_gib * GIB))

    monkeypatch.setattr(disk_space, "disk_usage", usage)
    if devs is not None:
        real = os.stat

        def stat(path, *a, **k):
            for prefix, dev in devs.items():
                if str(path).startswith(prefix):
                    return os.stat_result((0, 0, dev, 0, 0, 0, 0, 0, 0, 0))
            return real(path, *a, **k)

        monkeypatch.setattr(disk_space.os, "stat", stat)
    return calls


def test_floor_gib_default_is_ratio_clamped():
    """設定が無ければ大きさの 10% を 5 GiB 以上・20 GiB 以下に収める（290 GB は 20 GiB・10 GiB は 5 GiB へ上げる）。"""
    assert disk_space.floor_gib(290 * 10**9, None) == 20
    assert disk_space.floor_gib(50 * GIB, None) == pytest.approx(5)
    assert disk_space.floor_gib(200 * GIB, None) == pytest.approx(20)
    assert disk_space.floor_gib(10 * GIB, None) == 5
    assert disk_space.floor_gib(80 * GIB, None) == pytest.approx(8)


def test_floor_gib_uses_configured_value():
    assert disk_space.floor_gib(290 * GIB, 8) == 8
    assert disk_space.floor_gib(290 * GIB, 0) == 0


def test_floor_gib_without_policy_value_raises(monkeypatch):
    monkeypatch.setattr(limits, "policy", lambda name: limits.Policy(name, "s", ratio=0.1, min_gib=5))
    with pytest.raises(limits.LimitsError):
        disk_space.floor_gib(290 * GIB, None)


def test_configured_floor_absent_file_and_key(repo):
    assert disk_space.configured_floor(repo) is None
    _settings(repo, {"version": 1})
    assert disk_space.configured_floor(repo) is None
    _settings(repo, {"version": 1, "disk": {}})
    assert disk_space.configured_floor(repo) is None
    _settings(repo, {"version": 1, "disk": {"free_floor_gib": 0}})
    assert disk_space.configured_floor(repo) == 0
    _settings(repo, {"version": 1, "disk": {"free_floor_gib": 12.5}})
    assert disk_space.configured_floor(repo) == 12.5


@pytest.mark.parametrize(
    "body",
    ['{"version": 1, "disk": {"free_floor_gib": "8"}}', '{"version": 1, "disk": {"free_floor_gib": -1}}', '{"version": 1, "disk": 3}', "{"],
)
def test_check_invalid_floor_raises(repo, monkeypatch, body):
    """数でない・負・形の違う・JSON でない設定は、既定の値に置き換えずに `FloorInvalid` で止める（受け入れ条件 17）。"""
    _usage(monkeypatch, free_gib=100)
    _settings(repo, body)
    with pytest.raises(disk_space.FloorInvalid):
        disk_space.check([repo], repo)


def test_check_configured_floor_changes_verdict(repo, monkeypatch):
    """設定を書かなければ既定の下限（290 GiB → 20 GiB）、書けばその値で判定する（受け入れ条件 16）。"""
    _usage(monkeypatch, free_gib=10)
    assert [r.floor_gib for r in disk_space.check([repo], repo).low] == [20]
    _settings(repo, {"version": 1, "disk": {"free_floor_gib": 8}})
    got = disk_space.check([repo], repo)
    assert got.low == () and got.readings[0].floor_gib == 8
    _settings(repo, {"version": 1, "disk": {"free_floor_gib": 12}})
    assert [r.floor_gib for r in disk_space.check([repo], repo).low] == [12]


def test_host_free_from_nd_runtime_wins_when_smaller(repo, monkeypatch, tmp_path):
    """nd ランタイムが渡した PC 本体の空きがコンテナから見える空きより小さければ、その空きで下限を判断する（#6751）。"""
    _usage(monkeypatch, free_gib=245, total_gib=453)
    host = tmp_path / "host-disk.json"
    host.write_text(json.dumps({"free_bytes": 12 * GIB}), encoding="utf-8")
    env = {"NDF_HOST_DISK_FILE": str(host)}
    [low] = disk_space.check([repo], repo, env).low
    assert low.free_gib == pytest.approx(12) and low.floor_gib == 20
    host.write_text(json.dumps({"free_bytes": 300 * GIB}), encoding="utf-8")  # 大きい方は使わない
    assert disk_space.check([repo], repo, env).readings[0].free_gib == pytest.approx(245)


@pytest.mark.parametrize("body", [None, "{", json.dumps({"free_bytes": -1}), json.dumps({"free_bytes": "12"})])
def test_without_host_free_the_container_free_is_used(repo, monkeypatch, tmp_path, body):
    """PC 本体の空きを受け取れない環境（渡されない・読めない・形が違う）では今までどおりコンテナから見える空きで判断する（#6751）。"""
    _usage(monkeypatch, free_gib=245, total_gib=453)
    host = tmp_path / "host-disk.json"
    if body is not None:
        host.write_text(body, encoding="utf-8")
    got = disk_space.check([repo], repo, {"NDF_HOST_DISK_FILE": str(host)})
    assert got.low == () and got.readings[0].free_gib == pytest.approx(245)
    assert "コンテナから見える空きだけで確かめる" in " ".join(disk_space.unreadable_lines(got))
    assert disk_space.check([repo], repo, {}).host_note is None


def test_the_larger_of_the_pc_and_repository_floors_is_used(repo, monkeypatch, tmp_path):
    """所有PC の設定にも下限を書けて、リポジトリの値と大きい方が効く（#6247）。"""
    monkeypatch.setattr(settings, "CONTAINER_MARKERS", ())
    monkeypatch.delenv(settings.CONTAINER_ENV, raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    pc = tmp_path / "config" / "ndf" / "settings" / "pc.json"
    pc.parent.mkdir(parents=True)
    pc.write_text(json.dumps({"version": 1, "worktree": {"disk": {"free_floor_gib": 30}}}), encoding="utf-8")
    assert disk_space.configured_floor(repo) == 30
    _settings(repo, {"version": 1, "disk": {"free_floor_gib": 12}})
    assert disk_space.configured_floor(repo) == 30
    _settings(repo, {"version": 1, "disk": {"free_floor_gib": 40}})
    assert disk_space.configured_floor(repo) == 40


def test_check_equal_is_not_low_and_zero_reads_nothing(repo, monkeypatch):
    calls = _usage(monkeypatch, free_gib=8)
    _settings(repo, {"version": 1, "disk": {"free_floor_gib": 8}})
    assert disk_space.check([repo], repo).low == ()
    _settings(repo, {"version": 1, "disk": {"free_floor_gib": 0}})
    calls.clear()
    assert disk_space.check([repo], repo) == disk_space.Checked()
    assert calls == []


def test_check_groups_by_filesystem(repo, monkeypatch):
    """同じファイルシステムは 1 件にまとめ、別なら 2 件（DB の側だけ下回っても止まる。受け入れ条件 12）。"""
    a, b = repo / "a", repo / "b"
    a.mkdir()
    b.mkdir()
    calls = _usage(monkeypatch, free_gib=1, devs={str(a): 1, str(b): 1})
    got = disk_space.check([a, b, None], repo)
    assert [r.path for r in got.readings] == [a] and len(calls) == 1
    calls = _usage(monkeypatch, free_gib=1, devs={str(a): 1, str(b): 2})
    got = disk_space.check([a, b], repo)
    assert [r.path for r in got.low] == [a, b] and len(calls) == 2


def test_check_missing_dir_reads_the_nearest_parent_and_unreadable(repo, monkeypatch):
    calls = _usage(monkeypatch, free_gib=100)
    got = disk_space.check([repo / "no" / "such"], repo)
    assert calls == [str(repo)] and got.readings[0].path == repo / "no" / "such"

    def broken(path):
        raise PermissionError("denied")

    monkeypatch.setattr(disk_space, "disk_usage", broken)
    got = disk_space.check([repo], repo)
    assert got.readings == () and got.unreadable[0][0] == repo and "denied" in got.unreadable[0][1]
    assert disk_space.unreadable_lines(got)[0].startswith("ディスクの空きを読めない")


def test_summary_and_items_use_one_decimal_gib():
    reading = disk_space.Reading(Path("/work"), 4.24, 5.0)
    assert disk_space.stop_reason([reading], "作らない") == "/work の空き 4.2 GiB が下限 5.0 GiB を下回ったので、作らない。"
    got = disk_space.disk_items(disk_space.Checked((reading,)))
    assert got == [{"kind": "disk", "name": "/work", "free_gib": 4.2, "floor_gib": 5.0, "result": "low"}]


def test_check_is_fast(repo):
    """3 つのディレクトリの確認は 1 回あたり 0.1 秒以内（非機能の性能）。"""
    dirs = [repo, repo / ".ndf", Path("/")]
    started = time.monotonic()
    for _ in range(100):
        disk_space.check(dirs, repo)
    assert (time.monotonic() - started) / 100 < 0.1
