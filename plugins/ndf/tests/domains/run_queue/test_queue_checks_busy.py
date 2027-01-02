"""手元の検査の待ちが長く続く間、計画が新しい Issue と課題発見を始めない（#8212）。待ちは本物の待ちの記述から読む。"""

from __future__ import annotations

import contextlib
import json
import time
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf import slot_pool
from ndf.domains.queue import observe, plan, shape, start_holds, starts, status
from ndf.domains.queue.scope import ALL, AUTHORS
from ndf.testing import check_waits, slots

from .test_queue_discover import Discovering
from .test_queue_plan import MAIN, Fake, answer


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """検査の順番の記録の保存先。計画はここから待ちを読む。"""
    made = tmp_path / "slots"
    made.mkdir()
    monkeypatch.setenv(slots.SLOTS_DIR_ENV, str(made))
    monkeypatch.setattr(Fake, "checks_busy", staticmethod(start_holds.checks_busy))
    return made


@pytest.fixture
def main(tmp_path: Path) -> str:
    """設定を置けるメインディレクトリ。"""
    made = tmp_path / "main"
    (made / ".ndf").mkdir(parents=True)
    return str(made)


@contextlib.contextmanager
def _waiting(folder: Path, seconds: float) -> Iterator[None]:
    """`seconds` 秒前から順番を待つ検査。"""
    wait = check_waits.Wait(folder, 4, True, time.time() - seconds)
    wait.place(check_waits.CPU)
    try:
        yield
    finally:
        wait.remove()


def _queued() -> dict[str, Any]:
    """だれの Issue も流してよく、キューに #1 がある計画のリポジトリ。"""
    return {**shape.new_entry(), "queue": [1], AUTHORS: ALL}


def _look(main: str, entry: dict[str, Any]) -> dict[str, Any]:
    """1 周分の読み直しを計画の項目へ写す。"""
    seen = observe.look_repo(Fake([]), main, entry, [], datetime.now(timezone.utc), True)
    return {**entry, shape.CHECKS_BUSY: seen[shape.CHECKS_BUSY]}


def _state(entry: dict[str, Any], main: str = MAIN) -> dict[str, Any]:
    return {**shape.initial(), "concurrency": 3, "repos": {main: entry}}


def _begun(entry: dict[str, Any], main: str = MAIN) -> list[tuple[str, int, str]]:
    return starts.plan_starts(_state(entry, main), Fake([], concurrency=3), False)


def _check_items(folder: Path) -> list[dict[str, Any]]:
    return [i for i in status.state_result("queue", folder, None)["items"] if i["kind"] == "checks_busy"]


def test_待ちが_10_分を超えて続く間は_新しい_Issue_も課題発見も始めず_状態に続いた分が出る(
    folder: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(status, "stopping_runs", lambda main, entry: 0)
    world = Discovering([answer(queue=[1])], concurrency=3)
    with _waiting(folder, 12 * 60 + 5):
        plan.turn(tmp_path, world, [MAIN])
    assert [c for c in world.calls if c[0] in ("launch", "discover")] == []
    (item,) = _check_items(tmp_path)
    assert (item["name"], item["repo"], item["result"]) == (MAIN, MAIN, "checks_busy_stopped")
    assert "12 分" in item["reason"]


def test_待ちが無ければ_新しい_Issue_と課題発見を始める(folder: Path, tmp_path: Path) -> None:
    world = Discovering([answer(queue=[1])], concurrency=3)
    plan.turn(tmp_path, world, [MAIN])
    assert [c[0] for c in world.calls if c[0] in ("launch", "discover")] == ["launch", "discover"]


def test_待ちが解ければ_次の周で始め_状態の項目が消える(folder: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(status, "stopping_runs", lambda main, entry: 0)
    with _waiting(folder, 700):
        held = _look(MAIN, _queued())
    freed = _look(MAIN, held)
    begun, shown = [], []
    for entry in (held, freed):
        cycle = plan.Cycle("queue-cycle-1", "SUCCESS", 1, _state(entry))
        monkeypatch.setattr(status.plan, "last_cycle", lambda _folder, cycle=cycle: cycle)
        begun.append(_begun(entry))
        shown.append(len(_check_items(tmp_path)))
    assert begun == [[], [(MAIN, 1, starts.START)]]
    assert shown == [1, 0]


@pytest.mark.parametrize(("seconds", "limit", "held"), [(540, None, False), (660, None, True), (660, 1200, False), (120, 60, True)])
def test_境は設定の長さで_書かなければ_10_分(folder: Path, main: str, seconds: int, limit: Optional[int], held: bool) -> None:
    if limit is not None:
        (Path(main) / ".ndf/resources.json").write_text(json.dumps({"checks": {"hold_starts_seconds": limit}}))
    with _waiting(folder, seconds):
        assert (start_holds.checks_busy(main) is not None) is held


def test_待ちが続いていても_流れている仕事の続きは始める() -> None:
    entry = {**_queued(), shape.AGAIN: [5], shape.CHECKS_BUSY: "検査の待ちが 12 分続いている"}
    assert _begun(entry) == [(MAIN, 5, shape.AGAIN)]


@pytest.mark.parametrize("text", ["", "{", "[]", '{"since": "x", "cpus": 4, "is_big": true}'])
def test_待ちの記述が壊れていれば_新しい_Issue_を今のとおり始める(folder: Path, text: str) -> None:
    (folder / f"{check_waits.PREFIX}1-x.json").write_text(text)
    lock = slot_pool.try_lock(folder / f"{check_waits.PREFIX}1-x.lock")  # 置いたプロセスは生きている
    assert lock is not None
    assert _begun(_look(MAIN, _queued())) == [(MAIN, 1, starts.START)]
    lock.release()


@pytest.mark.parametrize("error", [PermissionError(13, "読めない"), ValueError("形が違う")])
def test_記録を読み書きできなければ_前の周に止めていても始める(folder: Path, monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    def refuse(_directory: Path, _own: Optional[Path] = None) -> list[check_waits.Waiter]:
        raise error

    monkeypatch.setattr(check_waits, "waiters", refuse)
    held = {**_queued(), shape.CHECKS_BUSY: "検査の待ちが 12 分続いている"}
    assert _begun(_look(MAIN, held)) == [(MAIN, 1, starts.START)]


def test_設定の値が誤っていれば_知らせて始める(folder: Path, main: str, capsys: pytest.CaptureFixture[str]) -> None:
    (Path(main) / ".ndf/resources.json").write_text('{"checks": {"hold_starts_seconds": 0}}')
    with _waiting(folder, 700):
        entry = _look(main, _queued())
    assert _begun(entry, main) == [(main, 1, starts.START)]
    assert "hold_starts_seconds" in capsys.readouterr().err
