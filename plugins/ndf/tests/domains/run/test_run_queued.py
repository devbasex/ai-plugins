"""#6343: 同時に流す数より多い Issue を渡すと、まだ始めていない Issue が `ndf run --status` に待機（`queued`）で並び順付きで出る。"""

from __future__ import annotations

import json
import os
import subprocess
import threading
from pathlib import Path
from typing import Any

import pytest
from ndf.domains.run import flow, lock, queued, report

from .test_run import Fake
from .test_run_lock import _run_all


def _states(folder: Path) -> dict[int, tuple[Any, Any]]:
    """`--status` の行の、Issue ごとの状態と並び順。"""
    return {int(r["name"][1:]): (r["result"], r.get("position")) for r in report.progress_rows(folder)}


def test_スロットより多い_Issue_は始まるまで待機で並び順付きで出て_始まると外れ_終われば残らない(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(lock.MACHINE_ENV, "a")
    folder = repo / ".ndf/run"
    folder.mkdir()
    earlier = flow.Job.open(10, folder, repo, Fake(repo))  # 前の回に止まった記録がある Issue
    earlier.data.update(status=flow.STOPPED, step="check", reason="CI が落ちた", pr=100)
    flow.keep(earlier)
    met = threading.Barrier(2, timeout=10)
    seen: dict[int, dict[int, tuple[Any, Any]]] = {}

    def finish(job: flow.Job) -> None:
        met.wait()  # 同時に流す 2 件がそろって始まってから読む
        seen[job.number] = _states(folder)
        met.wait()  # 2 件とも読み終えるまで終わらない（先に終えた方の次の Issue が始まって、もう片方の読みが変わらないように）
        job.data["status"] = flow.DONE

    _run_all(repo, monkeypatch, [7, 8, 9, 10], finish)  # 同時に流す数は 2
    while_first = seen[7]
    assert {n: s for n, s in while_first.items() if s[0] == "queued"} == {9: ("queued", 1), 10: ("queued", 2)}
    assert all(s[0] != "queued" for n, s in while_first.items() if n in (7, 8))  # 始まったものは待機に出ない
    rows = [r for r in report.progress_rows(folder) if r["name"] == "#10"]
    assert len(rows) == 1  # 1 つの Issue は 1 行だけ
    assert all(s[0] != "queued" for s in seen[9].values())  # 最後の 2 件が始まれば、待機は残らない
    assert all(s[0] != "queued" for s in _states(folder).values())
    assert queued.read(folder) == {}


def test_途中で終わった_ndf_run_の始まらなかった_Issue_は待機のまま残らない(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(lock.MACHINE_ENV, "a")
    folder = repo / ".ndf/run"

    def interrupt(job: flow.Job) -> None:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):  # Ctrl+C で始めていない Issue へ進まずに終わる
        _run_all(repo, monkeypatch, [7, 8, 9, 10], interrupt)
    assert all(s[0] != "queued" for s in _states(folder).values())
    # kill などで消せずに落ちた: 待たせていたプロセスがもう無ければ、記録が残っていても待機に出さない
    queued.write(folder, [11, 12])
    assert _states(folder)[12] == ("queued", 2)
    dead = subprocess.Popen(["true"])
    dead.wait()
    for path in (folder / queued.FOLDER).glob("*.json"):
        assert json.loads(path.read_text())["pid"] == os.getpid()
        path.write_text(json.dumps({**json.loads(path.read_text()), "pid": dead.pid}))
    assert 11 not in _states(folder) and 12 not in _states(folder)
