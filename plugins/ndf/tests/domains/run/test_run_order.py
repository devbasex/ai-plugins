"""`ndf run` のマージの順番（#5828）: 衝突を何度も解いた PR がマージされるまで、変えたファイルの重なる PR だけを待たせる。"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from ndf.domains.run import flow, order

from .test_run import Fake, drive

DEAD = 2**22 + 12345  # 使われていない pid


def _record(
    folder: Path, number: int, files: list[str], *, since: str = "2026-12-13T00:00:00+00:00", pid: int = 0, status: str = "running"
) -> Path:
    path = folder / f"{number}.json"
    held = {"pid": pid or os.getpid(), "files": files, "since": since}
    path.write_text(json.dumps({"issue": number, "status": status, "hold": held}))
    return path


def _job(folder: Path, number: int = 7) -> flow.Job:
    return flow.Job.open(number, folder, folder, Fake(folder))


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
    holder = _record(tmp_path, 509, ["a.txt"])
    sleeps: list[float] = []

    def sleep(seconds: float) -> None:  # 1 回待つ間に、押さえた Issue がマージされる
        sleeps.append(seconds)
        holder.write_text(json.dumps({"issue": 509, "status": "done", "hold": None}))

    monkeypatch.setattr(order.time, "sleep", sleep)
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
        held = json.loads((folder / "7.json").read_text())["hold"]
        assert held["files"] == ["a.txt"] and held["pid"] == os.getpid()  # 実際に変えたファイルで押さえている
        seen.append(order.ahead(flow.Job.open(8, folder, repo, outside), ["a.txt", "b.txt"]))
        seen.append(order.ahead(flow.Job.open(9, folder, repo, outside), ["b.txt"]))
        Fake.merge(outside, pr, head, checks, seconds, interval)

    outside.merge = merge  # type: ignore[method-assign]
    folder.mkdir(parents=True)
    (folder / "7.json").write_text(json.dumps({"issue": 7, "conflicts": 2}))  # 前の実行で衝突を 2 回解いた
    data = drive(repo, outside)
    assert data["status"] == "done"
    assert seen == [[7], []]  # 重なる #8 は待ち、重ならない #9 は待たない
    assert data["hold"] is None


def test_衝突が_1_回なら押さえない(repo: Path) -> None:
    outside = Fake(repo)
    folder = repo / ".ndf/run"
    folder.mkdir(parents=True)
    (folder / "7.json").write_text(json.dumps({"issue": 7, "conflicts": 1}))
    data = drive(repo, outside)
    assert (data["status"], data.get("hold")) == ("done", None)
