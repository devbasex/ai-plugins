"""`ndf run` のマージの順番（#5828）: 衝突を何度も解いた PR がマージされるまで、変えたファイルの重なる PR だけを待たせる。"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest
from ndf.domains.run import flow, order, record

from .test_run import Fake, drive

DEAD = 2**22 + 12345  # 使われていない pid


def _put(folder: Path, number: int, **values: object) -> None:
    """Issue の記録を `values` にして残す（記録の DB へ書く）。"""
    job = _job(folder, number)
    job.data.update(values)
    flow.keep(job)


def _record(
    folder: Path, number: int, files: list[str], *, since: str = "2026-12-13T00:00:00+00:00", pid: int = 0, status: str = "running"
) -> None:
    _put(folder, number, status=status, hold={"pid": pid or os.getpid(), "files": files, "since": since})


def _job(folder: Path, number: int = 7) -> flow.Job:
    return flow.Job.open(number, folder, folder, Fake(folder))


def _only_order_sleeps(monkeypatch: pytest.MonkeyPatch, sleep: Callable[[float], None]) -> None:
    """`order` の待ちだけを差し替える。`time.sleep` そのものを替えると、DBOS の通知を待つスレッドの `sleep` も混ざる。"""
    monkeypatch.setattr(order, "time", SimpleNamespace(sleep=sleep, monotonic=time.monotonic))


def test_変えたファイルが重なる押さえだけを先にし_重ならなければ待たない(tmp_path: Path) -> None:
    _record(tmp_path, 509, ["docs/a.md", "docs/b.md"])
    job = _job(tmp_path)
    assert order.ahead(job, ["docs/b.md", "src/x.py"]) == [509]
    assert order.ahead(job, ["src/x.py"]) == []


def test_止まった_Issue_と死んだプロセスの押さえは効かない(tmp_path: Path) -> None:
    _record(tmp_path, 509, ["a.txt"], status="stopped")
    _record(tmp_path, 510, ["a.txt"], pid=DEAD)
    assert order.ahead(_job(tmp_path), ["a.txt"]) == []


def test_押さえた_PR_どうしは先に押さえた方を先にする(tmp_path: Path) -> None:
    _record(tmp_path, 509, ["a.txt"], since="2026-12-13T00:00:00+00:00")
    _record(tmp_path, 511, ["a.txt"], since="2026-12-13T02:00:00+00:00")
    job = _job(tmp_path)
    job.save(hold={"pid": os.getpid(), "files": ["a.txt"], "since": "2026-12-13T01:00:00+00:00"})
    assert order.ahead(job, ["a.txt"]) == [509]


def test_押さえが外れるまで待ち_上限を過ぎたら止めずに進む(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _record(tmp_path, 509, ["a.txt"])
    sleeps: list[float] = []

    def sleep(seconds: float) -> None:  # 1 回待つ間に、押さえた Issue がマージされる
        sleeps.append(seconds)
        _put(tmp_path, 509, status="done", hold=None)

    _only_order_sleeps(monkeypatch, sleep)
    order.wait_turn(_job(tmp_path), ["a.txt"], 60, 5)
    assert sleeps == [5]

    _record(tmp_path, 509, ["a.txt"])
    order.wait_turn(_job(tmp_path), ["a.txt"], 0, 5)  # 上限 0 秒: 待たずに進み、失敗にしない


def test_衝突を_2_回解いた_PR_はマージまで押さえ_重なる_Issue_を待たせ_マージしたら外す(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outside = Fake(repo)
    folder = repo / ".ndf/run"
    seen: list[list[int]] = []

    def merge(pr: int, head: str, checks: object, seconds: float, interval: float, method: object = None) -> None:
        held = record.read(folder, 7)["hold"]  # 工程の途中の記録も読める
        assert held["files"] == ["a.txt"] and held["pid"] == os.getpid()  # 実際に変えたファイルで押さえている
        seen.append(order.ahead(flow.Job.open(8, folder, repo, outside), ["a.txt", "b.txt"]))
        seen.append(order.ahead(flow.Job.open(9, folder, repo, outside), ["b.txt"]))
        Fake.merge(outside, pr, head, checks, seconds, interval)

    outside.merge = merge  # type: ignore[method-assign]
    _put(folder, 7, conflicts=2)  # 前の実行で衝突を 2 回解いた
    data = drive(repo, outside)
    assert data["status"] == "done"
    assert seen == [[7], []]  # 重なる #8 は待ち、重ならない #9 は待たない
    assert data["hold"] is None


def test_衝突が_1_回なら押さえない(repo: Path) -> None:
    outside = Fake(repo)
    folder = repo / ".ndf/run"
    _put(folder, 7, conflicts=1)
    data = drive(repo, outside)
    assert (data["status"], data.get("hold")) == ("done", None)


def test_デフォルトブランチの_CI_が落ちている間は直す_Issue_のほかはマージを待ち_求めが消えたら続く(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    order.hold_merges(tmp_path, 900, "デフォルトブランチ main の CI が落ちている")
    assert order.merges_held(tmp_path, 7) == "デフォルトブランチ main の CI が落ちている"
    assert order.merges_held(tmp_path, 900) is None  # 直す Issue はマージする
    sleeps: list[float] = []

    def sleep(seconds: float) -> None:  # 1 回待つ間に直る
        sleeps.append(seconds)
        order.lift_merges(tmp_path)

    _only_order_sleeps(monkeypatch, sleep)
    order.wait_base(_job(tmp_path), 5)
    assert sleeps == [5]


def test_止めを書いたプロセスが死んでいれば止めは効かない(tmp_path: Path) -> None:
    order.hold_merges(tmp_path, 900, "落ちている")
    (tmp_path / order.BASE_HOLD).write_text('{"pid": %d, "fix": 900, "reason": "落ちている"}' % DEAD)
    assert order.merges_held(tmp_path, 7) is None


def test_デフォルトブランチの_CI_が落ちている間は_ndf_run_がマージしない(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    outside = Fake(repo)
    folder = repo / ".ndf/run"
    order.hold_merges(folder, 900, "落ちている")
    merged: list[int] = []
    real = outside.merge

    def merge(pr: int, *args: object, **kw: object) -> None:
        merged.append(pr)
        real(pr, *args, **kw)  # type: ignore[arg-type]

    def sleep(seconds: float) -> None:  # 待つ間はマージしていない。直ったら止めが消える
        assert merged == []
        order.lift_merges(folder)

    outside.merge = merge  # type: ignore[method-assign]
    _only_order_sleeps(monkeypatch, sleep)
    data = drive(repo, outside)
    assert data["status"] == "done" and len(merged) == 1
