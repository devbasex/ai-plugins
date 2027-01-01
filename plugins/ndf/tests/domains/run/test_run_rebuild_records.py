"""実行の記録が壊れたら止まり続け、`ndf run --rebuild` の 1 回で作り直せるようになる（#8064）。"""

from __future__ import annotations

import fcntl
import json
import multiprocessing
import os
import socket
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from ndf import process_start
from ndf.core import durable_locks, places
from ndf.core.json_files import write_json
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import runner, status
from ndf.domains.run import advance, cli, record

from .test_run import Fake, drive


@pytest.fixture
def store(repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """#7 を流し終えた実行の記録の保存先。"""
    monkeypatch.chdir(repo)
    assert drive(repo, Fake(repo))["status"] == "done"
    record.stop_dbos()
    return repo / ".ndf/run"


def _break_head(folder: Path) -> None:
    """DB の先頭を壊す。1 日 1 回の検査は済んだばかりなので、読むまで見つからない。"""
    with open(folder / record.FILE, "r+b") as db:
        db.write(b"\0" * 100)


def _break_body(folder: Path) -> None:
    """DB の最後のページを壊し、検査を前の日に済ませたことにする。開いただけでは例外にならず、検査で見つかる。"""
    path = folder / record.FILE
    size = path.stat().st_size
    with open(path, "r+b") as db:
        db.seek(size - 4096)
        db.write(b"\xff" * 4096)
    os.utime(path.with_suffix(".checked"), (0, 0))


def _last(capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    return dict(json.loads(capsys.readouterr().out.strip().splitlines()[-1]))


def _files(folder: Path) -> dict[str, bytes]:
    """保存先のファイルの中身（使用中のロックは除く）。"""
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*") if p.is_file() and p.name != durable_locks.USE_LOCK}


def _hold(folder: Path, ready: Any, done: Any) -> None:
    record.hold_store(folder, "tmux -L ndf-run-main-1 attach")
    ready.set()
    done.wait(60)


@contextmanager
def _held_by_other(folder: Path) -> Iterator[int]:
    """別のプロセスが `folder` の記録を開いている間。そのプロセスの番号を渡す。"""
    context = multiprocessing.get_context("fork")
    ready, done = context.Event(), context.Event()
    child = context.Process(target=_hold, args=(folder, ready, done))
    child.start()
    assert ready.wait(60)
    try:
        yield int(child.pid or 0)
    finally:
        done.set()
        child.join(60)


@pytest.mark.parametrize("breaks", [_break_head, _break_body], ids=["先頭", "中身"])
def test_壊れた実行の記録は_rebuild_を打つまで何度打っても同じ文で止まり_1_回で作り直せる(
    store: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, breaks: Any
) -> None:
    breaks(store)
    monkeypatch.setattr(advance, "make_outside", lambda *_args: pytest.fail("壊れているのに Issue を始めた"))
    told = []
    for argv in (["7"], ["--status"], ["7"], ["--report"]):
        assert cli.main(argv) != 0
        got = _last(capsys)
        assert got["cause"]["kind"] == "store_broken"
        told.append(got["summary"])
        assert not (store / record.FILE).exists()
    assert len(set(told)) == 1
    [moved] = (store / "broken").glob("*.sqlite")
    for part in (str(moved), "引き継ぐものは無く", "GitHub の今の状態から", "失うもの: 使用量の合計", "ndf run --rebuild"):
        assert part in told[0]

    kept = moved.read_bytes()
    assert cli.main(["--rebuild"]) == 0
    assert str(moved) in _last(capsys)["summary"]
    assert moved.read_bytes() == kept
    assert cli.main(["--status"]) == 0
    assert record.read_all(store) == {}
    record.launch_for(store)  # 空の記録から始まる
    assert (store / record.FILE).exists()


def test_記録を使うプロセスが動いていれば_rebuild_は何も変えずに_番号と画面への入り方を出して断る(
    store: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _break_head(store)
    assert cli.main(["--status"]) != 0
    before = _files(store)
    with _held_by_other(store) as pid:
        capsys.readouterr()
        assert cli.main(["--rebuild"]) != 0
        got = _last(capsys)
        assert got["cause"]["kind"] == "store_in_use"
        assert f"pid {pid}" in got["summary"] and "tmux -L ndf-run-main-1 attach" in got["summary"]
        assert _files(store) == before
    assert cli.main(["--rebuild"]) == 0


def test_supervisor_が動いていれば_実行の記録を開いていなくても_rebuild_は断る(store: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _break_head(store)
    assert cli.main(["--status"]) != 0
    before = _files(store)
    pid = os.getppid()
    attach = "tmux -L ndf-run-main-9 attach"
    queue = places.prepare("ndf-queue", store.parents[1])
    row = {"pid": pid, "pid_start": process_start.recorded_start(pid), "host": socket.gethostname(), "attach": attach}
    write_json(queue / runner.RUNNER, row)
    capsys.readouterr()
    assert cli.main(["--rebuild"]) != 0
    got = _last(capsys)
    assert f"ndf supervisor（pid {pid}" in got["summary"] and attach in got["summary"]
    assert _files(store) == before


def test_壊れていなければ_rebuild_は作り直す必要が無いと出し_記録も退避したファイルも変えない(
    store: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (store / "broken").mkdir()
    (store / "broken/dbos-old.sqlite").write_bytes(b"old")
    before = _files(store)
    assert cli.main(["--rebuild"]) == 0
    assert "作り直す必要が無い" in _last(capsys)["summary"]
    assert _files(store) == before


def test_計画の記録は_壊れて退避した後_次の起動が空から始まる(tmp_path: Path) -> None:
    folder = tmp_path / "queue"
    record.launch_for(folder, rebuilds=False)
    record.stop_dbos()
    _break_body(folder)
    with pytest.raises(durable_locks.StoreBroken) as got:
        record.launch_for(folder, rebuilds=False)
    assert not isinstance(got.value, durable_locks.RebuildNeeded)
    assert len(list((folder / "broken").glob("*.sqlite"))) == 1 and not (folder / "rebuild.json").exists()
    record.launch_for(folder, rebuilds=False)
    assert (folder / record.FILE).exists()


def _try_exclusive(path: Path, got: Any) -> None:
    with open(path) as handle:
        got.put(durable_locks.try_flock(handle, fcntl.LOCK_EX))


def _other_can_take(path: Path) -> bool:
    context = multiprocessing.get_context("fork")
    got = context.Queue()
    child = context.Process(target=_try_exclusive, args=(path, got))
    child.start()
    child.join(60)
    return bool(got.get(timeout=10))


def test_計画の記録を開いている間は_別のプロセスが使用中のロックを排他で取れず_閉じると取れる(tmp_path: Path) -> None:
    folder = tmp_path / "queue"
    record.launch_for(folder, rebuilds=False)
    assert not _other_can_take(folder / durable_locks.USE_LOCK)
    record.stop_dbos()
    assert _other_can_take(folder / durable_locks.USE_LOCK)


def test_実行の記録が壊れていても_計画を止められるよう_動いている_ndf_run_をロックで見分ける(store: Path) -> None:
    _break_head(store)
    main = str(store.parents[1])
    with _held_by_other(store):
        assert status.stopping_runs(main, {"running": [7]}) == 1
    assert status.stopping_runs(main, {"running": [7]}) == 0


def test_計画が読む実行の記録が壊れていれば_supervisor_も作り直し方を出して止まる(
    store: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _break_head(store)
    monkeypatch.setattr(queue_cli, "_dispatch", lambda _argv: record.read_all(store))
    assert queue_cli.main(["--status"]) != 0
    assert "ndf run --rebuild" in _last(capsys)["summary"]
