"""自作の再試行・待ちを tenacity へ置き換えた箇所の、試す回数・待つ秒・上限での終わり方（#4330）。"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

import pytest

from ndf.contracts import limits
from ndf.core import durable
from ndf.domains.relay import account_files, account_login, account_sync


class FakeTime:
    """`time` の代わり。眠ると時刻が進み、`on_sleep` があれば眠るたびに呼ぶ。"""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []
        self.on_sleep: Callable[[int], None] = lambda n: None

    def monotonic(self) -> float:
        return self.now

    def time(self) -> float:
        return 1_000_000.0 + self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds
        self.on_sleep(len(self.sleeps))


@pytest.fixture
def fake_time(monkeypatch: pytest.MonkeyPatch) -> FakeTime:
    fake = FakeTime()
    for module in (account_files, account_login, account_sync):
        monkeypatch.setattr(module, "time", fake)
    return fake


def _sleeps_until(limit: float, step: float) -> list[float]:
    """時刻を `step` ずつ進め、上限の時刻に届くまでの眠り（実装と同じ足し方で数える）。"""
    now, deadline, out = 0.0, 0.0 + limit, []
    while now < deadline:
        out.append(step)
        now += step
    return out


# --- core/durable.py の prepare_store ---------------------------------------------------------------


def _prepare_with(monkeypatch: pytest.MonkeyPatch, held: list[bool], aligns: list[object]) -> list[float]:
    sleeps: list[float] = []
    monkeypatch.setattr(durable, "_hold_if_current", lambda root: held.pop(0))

    def align(root: Path, now: object) -> object:
        got = aligns.pop(0)
        if isinstance(got, Exception):
            raise got
        return got

    monkeypatch.setattr(durable, "_align_store", align)
    monkeypatch.setattr(durable, "_report_retired", lambda root, moved: 3)
    monkeypatch.setattr(durable.time, "sleep", sleeps.append)
    return sleeps


def test_prepare_store_waits_longer_after_each_busy_try(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    busy = durable.StoreInUse("busy", (tmp_path / "a",))
    moved = tmp_path / "old"
    sleeps = _prepare_with(monkeypatch, [False, False, False, True], [busy, busy, moved])
    got = durable.prepare_store(tmp_path)
    assert got == durable.StoreReady(tmp_path, moved, 3)
    assert sleeps == [0.05, 0.1]


def test_prepare_store_gives_up_after_the_attempts_with_the_last_busy_paths(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    attempts = int(limits.value(durable.PREPARE, "attempts"))
    busy = [durable.StoreInUse("busy", (tmp_path / f"p{n}",)) for n in range(attempts)]
    sleeps = _prepare_with(monkeypatch, [False] * (attempts + 1), list(busy))
    with pytest.raises(durable.StoreInUse) as err:
        durable.prepare_store(tmp_path)
    assert err.value.paths == (tmp_path / f"p{attempts - 1}",)
    assert "そろえられない" in str(err.value)
    assert sleeps == [pytest.approx(0.05 * n) for n in range(1, attempts + 1)]


def test_prepare_store_does_not_retry_other_stops(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    sleeps = _prepare_with(monkeypatch, [False], [durable.StoreRetireBusy("old", ())])
    with pytest.raises(durable.StoreRetireBusy):
        durable.prepare_store(tmp_path)
    assert sleeps == []


# --- progress/run.py の _work_lock -------------------------------------------------------------------


# --- domains/relay/account_files.py の更新の排他 ------------------------------------------------------------


def test_refresh_lock_waits_until_the_limit(fake_time: FakeTime, tmp_path: Path) -> None:
    (tmp_path / account_files.REFRESH_LOCK).mkdir()
    d = os.open(tmp_path, os.O_RDONLY)
    try:
        assert account_files._take_lock_at(d, 0.25) == account_files.BUSY
    finally:
        os.close(d)
    assert fake_time.sleeps == _sleeps_until(0.25, 0.1)


def test_refresh_lock_is_taken_once_released(fake_time: FakeTime, tmp_path: Path) -> None:
    lock = tmp_path / account_files.REFRESH_LOCK
    lock.mkdir()
    fake_time.on_sleep = lambda n: lock.rmdir() if n == 2 else None
    d = os.open(tmp_path, os.O_RDONLY)
    try:
        assert account_files._take_lock_at(d, 5.0) is None
    finally:
        os.close(d)
    assert lock.is_dir() and fake_time.sleeps == [0.1, 0.1]


def test_refresh_lock_returns_other_os_errors(fake_time: FakeTime, tmp_path: Path) -> None:
    f = tmp_path / "file"
    f.write_text("")
    d = os.open(f, os.O_RDONLY)
    try:
        assert account_files._take_lock_at(d, 5.0) == os.strerror(20)
    finally:
        os.close(d)
    assert fake_time.sleeps == []


# --- domains/relay/account_sync.py の claude 本体と同じ錠 ---------------------------------------------------


def test_claude_lock_times_out_while_another_holds_it(fake_time: FakeTime, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(account_sync, "_stale", lambda lock: False)
    path = tmp_path / "account.json"
    Path(f"{path}.lock").mkdir()
    with pytest.raises(TimeoutError), account_sync._claude_lock(path):
        pass
    assert fake_time.sleeps == _sleeps_until(limits.seconds("claude-account-dir.lock"), 0.05)


def test_claude_lock_takes_over_a_stale_lock_without_sleeping(fake_time: FakeTime, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "account.json"
    lock = Path(f"{path}.lock")
    lock.mkdir()

    def stale(found: Path) -> bool:
        found.rmdir()
        return True

    monkeypatch.setattr(account_sync, "_stale", stale)
    with account_sync._claude_lock(path):
        assert lock.is_dir()
    assert not lock.exists() and fake_time.sleeps == []


# --- domains/relay/account_login.py のログインの URL の待ち -------------------------------------------------


class _Proc:
    def __init__(self, code: int | None = None) -> None:
        self.code = code

    def poll(self) -> int | None:
        return self.code


def test_login_url_is_read_once_written(fake_time: FakeTime, tmp_path: Path) -> None:
    out = tmp_path / "out.txt"
    url = "https://claude.ai/oauth/authorize?x=1"
    fake_time.on_sleep = lambda n: out.write_text(f"open \x1b[1m{url}\x1b[0m\n") if n == 2 else None
    assert account_login._read_url(out, _Proc()) == url
    assert fake_time.sleeps == [account_login.POLL_INTERVAL] * 2


def test_login_url_stops_when_the_process_ends(fake_time: FakeTime, tmp_path: Path) -> None:
    assert account_login._read_url(tmp_path / "missing.txt", _Proc(1)) is None
    assert fake_time.sleeps == []


def test_login_url_gives_up_at_the_deadline(fake_time: FakeTime, tmp_path: Path) -> None:
    assert account_login._read_url(tmp_path / "missing.txt", _Proc()) is None
    assert fake_time.sleeps == _sleeps_until(limits.seconds("relay.login-url"), account_login.POLL_INTERVAL)
