"""#6983: マージの工程の途中で `ndf run` のプロセスが消えた Issue を立て直すと、衝突を解く工程まで進む。
プロセスが例外かシグナルで終わるときは、理由を標準エラーと止まりの記録に残し、`ndf run --status` が `lost` の行に出す。"""

from __future__ import annotations

import contextlib
import io
import signal
import socket
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.domains.run import advance, children, flow, queued, stops
from ndf.domains.run import cli as run_cli
from ndf.domains.run.outside import Outside

from .conftest import git
from .test_run import Fake, _with_phase
from .test_run_merge import Conflicting
from .test_run_order import DEAD
from .test_run_stop import _results


class Vanished(BaseException):
    """プロセスが消えた代わり（どの `except Exception` にも捕まらずに工程を抜ける）。"""


class DiesInMerge(Fake):
    """マージの工程の、CI とマージを待つ間に消える。"""

    def merge(self, pr: int, head: str, checks: object, seconds: float, interval: float, method: Optional[str] = None) -> None:
        self.calls.append("merge")
        raise Vanished()


class Dirty(Conflicting):
    """立て直した時点で、PR がマージ先と衝突している（`CONFLICTING`・`DIRTY`）GitHub。送ったマージは通す。"""

    def __init__(self, head: Any) -> None:
        super().__init__(head)
        self.mergeable = False

    def merge(self, number: int, expect_head: str, method: Optional[str]) -> Any:
        from ndf.adapters.github_merge import MergeOutcome

        self.sent += 1
        self.merged = True
        return MergeOutcome(True, None, "マージした", expect_head)


def _lost_in_merge(repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Issue 7 を、マージの工程の途中で消えた（記録が `running`・`merge` のまま、進めていたプロセスが居ない）形にし、記録の保存先を返す。"""
    _with_phase(repo, "initial")
    monkeypatch.chdir(repo)
    monkeypatch.setattr(run_cli.git.Git, "remote_repo", lambda self: "o/r")
    monkeypatch.setattr(advance, "Outside", lambda main, name, tools, account=None: DiesInMerge(main))
    with monkeypatch.context() as patched, pytest.raises(Vanished):
        # 進めていたのは、もう居ないプロセス
        patched.setattr(flow, "_owner", lambda: {"pid": DEAD, "pid_start": 1.0, "host": socket.gethostname()})
        advance.run_all([7], None, repo)
    return repo / ".ndf/run"


def _status(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """`ndf run --status 7` の行。"""
    results = _results(monkeypatch)
    assert run_cli.main(["--status", "7"]) == 0
    [row] = results[-1]["items"]
    return row


def _terminated(_pool: Any, jobs: list[flow.Job], _main: Path) -> None:
    """Issue を流している間に、メインのスレッドが SIGTERM を受ける。本当には終わらないので、終わったプロセスと同じく待機の記録は残さない。"""
    signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
    queued.dequeue(jobs[0].folder, [j.number for j in jobs])


def _ending(repo: Path, monkeypatch: pytest.MonkeyPatch, broken: Optional[Callable[[flow.Job], None]] = None) -> tuple[Path, str]:
    """マージの工程で消えた Issue 7 を立て直し、流している途中で終わる。`broken` があれば Issue の工程の中でそれが起き、
    無ければメインのスレッドが SIGTERM を受ける（本当には終わらない）。記録の保存先と、標準エラーに出した文を返す。"""
    folder = _lost_in_merge(repo, monkeypatch)
    if broken is not None:
        monkeypatch.setattr(advance.flow, "run", lambda job, *_: broken(job))
    else:
        monkeypatch.setattr(children.os, "kill", lambda pid, signum: None)
        monkeypatch.setattr(advance, "_advance_all", _terminated)
    err = io.StringIO()
    with monkeypatch.context() as patched:
        patched.setattr(sys, "stderr", err)
        with contextlib.suppress(RuntimeError):
            advance.run_all([7], None, repo)
    return folder, err.getvalue()


def test_衝突している_PR_の_Issue_をマージの工程で消えた後に立て直すと_衝突を解く工程まで進んでマージする(
    repo: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    folder = _lost_in_merge(repo, monkeypatch)
    other = tmp_path / "other"  # 消えている間に、マージ先の同じ行が変わる
    git(tmp_path, "clone", "-q", str(tmp_path / "origin.git"), str(other))
    (other / "a.txt").write_text("other\n")
    git(other, "commit", "-qam", "別の変更")
    git(other, "push", "-q")
    hub = Dirty(lambda: git(tmp_path / "origin.git", "rev-parse", "run/7").strip())

    class Again(Fake):
        def _hub(self) -> Any:
            return hub

        def merge(self, pr: int, *args: Any, **kwargs: Any) -> Optional[str]:
            self.calls.append("merge")
            return Outside.merge(self, pr, *args, **kwargs)

    monkeypatch.setattr(advance, "Outside", lambda main, name, tools, account=None: Again(main))
    [job] = advance.run_all([7], None, repo)  # again: 同じ番号でもう一度流す
    steps = [t["step"] for t in job.data["times"]]
    assert job.data["status"] == flow.DONE
    assert steps[steps.index("merge") :].count("resolve") == 1  # マージの工程から、衝突を解く工程へ進んだ
    assert (job.data["conflicts"], hub.sent) == (1, 1)
    assert stops.read(folder, [7]) == {}


def test_消えた後の_status_は_マージの工程の_lost_で出す(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _lost_in_merge(repo, monkeypatch)
    row = _status(monkeypatch)
    assert (row["result"], row["step"]) == ("lost", "merge")


def test_SIGTERM_で終わる_ndf_run_は_理由を止まりの記録と標準エラーに残し_status_が_lost_の行に出す(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder, err = _ending(repo, monkeypatch)
    note = stops.read(folder, [7])[7]
    assert (note["kind"], note["cause"]) == (stops.ENDED, "シグナル SIGTERM を受けた")
    assert note["detail"] in err and "工程 merge" in note["detail"]
    row = _status(monkeypatch)
    assert (row["result"], row["step"], row["reason"], row["stop"]["kind"]) == ("lost", "merge", note["detail"], stops.ENDED)


def test_例外が抜けて終わる_ndf_run_は_例外の型と文を止まりの記録と標準エラーに残す(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(job: flow.Job) -> None:
        raise RuntimeError("記録の DB を開けない")

    folder, err = _ending(repo, monkeypatch, broken)
    note = stops.read(folder, [7])[7]
    assert note["kind"] == stops.ENDED
    # 例外の型と文の後に、例外に最も近い NDF の関数と行を添える（#7647）
    assert note["cause"].startswith("例外 RuntimeError: 記録の DB を開けない。例外の出た所: RuntimeError ndf.domains.run.advance.")
    assert note["detail"] in err
    assert _status(monkeypatch)["reason"] == note["detail"]


def test_止めた側が先に書いた止まりの記録は_シグナルで終わる理由で上書きしない(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = repo / ".ndf/run"
    real = stops.unset

    def emergency_written(where: Path, numbers: Any) -> None:  # 流し始めた後に、緊急停止が止まりの記録を書いてから SIGTERM を送る
        real(where, numbers)
        stops.write(where, [7], stops.emergency_note("merge", {}), "緊急停止で止めた")

    monkeypatch.setattr(advance.stops, "unset", emergency_written)
    _ending(repo, monkeypatch)
    assert stops.read(folder, [7])[7]["kind"] == stops.EMERGENCY
