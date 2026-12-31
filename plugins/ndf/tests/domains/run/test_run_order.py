"""`ndf run` のマージの順番（#5828・#6083）: 先に merge の工程に着いた PR がマージされるまで、変えたファイルの重なる PR だけを待たせる。"""

from __future__ import annotations

import json
import os
import socket
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Optional

import pytest
from ndf import process_start
from ndf.adapters import git as git_adapter
from ndf.contracts import result
from ndf.domains.queue import own_locks, run_progress
from ndf.domains.run import claims, flow, lock, order, pulse, record, report, step_progress, upgrade
from ndf.domains.run.outside import Answer, Behind, Failed
from ndf.domains.run.spend import Spend

from .conftest import git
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
    who = pid or os.getpid()
    _put(folder, number, status=status, hold={"pid": who, "start": process_start.recorded_start(who), "files": files, "since": since})


def _job(folder: Path, number: int = 7) -> flow.Job:
    return flow.Job.open(number, folder, folder, Fake(folder))


def _swap_sleep(monkeypatch: pytest.MonkeyPatch, sleep: Callable[[float], None]) -> None:
    """`order` の待ちだけを差し替える。`time.sleep` そのものを替えると、記録の DB のスレッドの待ちまで数えてしまう。"""
    monkeypatch.setattr(order, "time", SimpleNamespace(sleep=sleep, monotonic=time.monotonic, time=time.time))


def test_変えたファイルが重なる押さえだけを先にし_重ならなければ待たない(tmp_path: Path) -> None:
    _record(tmp_path, 509, ["docs/a.md", "docs/b.md"])
    job = _job(tmp_path)
    assert order.ahead(job, ["docs/b.md", "src/x.py"]) == [509]
    assert order.ahead(job, ["src/x.py"]) == []


def test_止まった_Issue_と死んだプロセスの押さえは効かない(tmp_path: Path) -> None:
    _record(tmp_path, 509, ["a.txt"], status="stopped")
    _record(tmp_path, 510, ["a.txt"], pid=DEAD)
    assert order.ahead(_job(tmp_path), ["a.txt"]) == []


APPROVED = [{"step": "approve_merge", "approved": True, "reason": None, "at": "2026-12-16T13:00:00+00:00"}]


def test_承認が済んでマージを待つ_PR_の押さえは_プロセスが終わっていても効き_却下の後の待ちは効かない(tmp_path: Path) -> None:
    """承認の後に止まって聞き直しかマージを待つ間に、同じファイルの PR を先にマージさせない（#6350）。"""
    _record(tmp_path, 509, ["a.txt"], pid=DEAD, status="waiting")
    _put(tmp_path, 509, approvals=APPROVED)
    _record(tmp_path, 510, ["a.txt"], pid=DEAD, status="waiting")
    _put(tmp_path, 510, approvals=[*APPROVED, {**APPROVED[0], "approved": False}])
    assert order.ahead(_job(tmp_path), ["a.txt"]) == [509]


def test_承認が済んだ_PR_は再実行しても列の位置を保つ(tmp_path: Path) -> None:
    job = _job(tmp_path)
    old = "2026-12-13T00:00:00+00:00"
    job.save(hold={"pid": DEAD, "files": ["a.txt"], "since": old}, merge_approved_head="a" * 40)
    order.claim_turn(job, ["a.txt"])
    assert job.data["hold"]["since"] == old


def test_押さえた_PR_どうしは先に押さえた方を先にする(tmp_path: Path) -> None:
    _record(tmp_path, 509, ["a.txt"], since="2026-12-13T00:00:00+00:00")
    _record(tmp_path, 511, ["a.txt"], since="2026-12-13T02:00:00+00:00")
    job = _job(tmp_path)
    job.save(hold={"pid": os.getpid(), "files": ["a.txt"], "since": "2026-12-13T01:00:00+00:00"})
    assert order.ahead(job, ["a.txt"]) == [509]


def test_押さえが外れるまで待ち_承認か人のマージを待つ相手は上限を過ぎたら追い越す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _record(tmp_path, 509, ["a.txt"])
    sleeps: list[float] = []

    def sleep(seconds: float) -> None:  # 1 回待つ間に、押さえた Issue がマージされる
        sleeps.append(seconds)
        _put(tmp_path, 509, status="done", hold=None)

    _swap_sleep(monkeypatch, sleep)
    order.wait_turn(_job(tmp_path), ["a.txt"], 60, 5)
    assert sleeps == [5]

    _record(tmp_path, 509, ["a.txt"], status="waiting")
    _put(tmp_path, 509, approvals=APPROVED)
    assert order.wait_turn(_job(tmp_path), ["a.txt"], 0, 5) is order.Turn.MINE  # 上限 0 秒: 待たずに進み、失敗にしない
    assert sleeps == [5]


def test_順番を待つ間は記録の時刻が進み続けて_queue_stall_を超えても止まりにならず_status_に待つ相手が出る(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _record(tmp_path, 509, ["a.txt"])
    job = _job(tmp_path)
    job.save(
        status="running", step="merge", pid=os.getpid(), pid_start=process_start.recorded_start(os.getpid()), host=socket.gethostname()
    )
    t0, elapsed = datetime(2026, 12, 17, tzinfo=timezone.utc), [0.0]
    monkeypatch.setattr(pulse, "clock", lambda: elapsed[0])
    monkeypatch.setattr(flow, "now", lambda: (t0 + timedelta(seconds=elapsed[0])).isoformat(timespec="seconds"))
    seen: list[tuple[Optional[str], Optional[str]]] = []

    def sleep(seconds: float) -> None:  # 偽の時計で 30 秒ずつ 1 時間待つ間に読み、最後に #509 がマージされる
        elapsed[0] += seconds
        row = report.status_row(job.data)
        assert result.emit(result.result("run", result.OK, "進み具合", items=[row])) == 0  # `ndf run --status` の形に通る
        seen.append((run_progress.stalled_reason(row, t0 + timedelta(seconds=elapsed[0])), row["reason"]))
        if elapsed[0] >= 3600:
            _put(tmp_path, 509, status="done", hold=None)

    _swap_sleep(monkeypatch, sleep)
    with pulse.watch_step(job.save):  # 工程の中の動きを記録へ映す口（`keeping.record_progress`）と同じく記録を書く
        order.wait_turn(job, ["a.txt"], 7200, 30)
    assert len(seen) == 120 and [s for s, _ in seen] == [None] * 120  # 1 時間待っても止まりにならない
    assert all(r is not None and r.startswith("#509 のマージを待っている") for _, r in seen)
    assert job.data["waiting"] is None


def test_順番を待つ記録の_waiting_があっても記録が古いままなら_固まっているとして最後に工程を記録した時刻を出す(tmp_path: Path) -> None:
    job = _job(tmp_path)
    old = "2026-12-17T19:32:00+00:00"
    job.data.update(
        status="running", step="merge", pid=os.getpid(), pid_start=process_start.recorded_start(os.getpid()), host=socket.gethostname(),
        waiting={"kind": "turn", "issues": [509], "since": old}, updated_at=old,
    )  # fmt: skip
    got = run_progress.stalled_reason(report.status_row(job.data), datetime.fromisoformat(old) + timedelta(minutes=77))
    assert got is not None and got.startswith("固まっている") and "merge" in got and old in got


def test_CI_の失敗を直す間は順番を譲り_直したら押さえた時刻のまま列へ戻る(repo: Path) -> None:
    outside = Fake(repo)
    outside.merge_errors = [Failed("CI の e2e が落ちた", "ログ")]
    folder = repo / ".ndf/run"
    later = flow.Job.open(8, folder, repo, outside)  # 後から押さえた、CI の通った PR
    later.data["hold"] = {"pid": os.getpid(), "files": ["a.txt"], "since": "2999-01-01T00:00:00+00:00"}
    seen: list[tuple[str, list[int]]] = []
    since: list[str] = []
    real_merge, real_ask = outside.merge, outside.ask

    def merge(pr: int, *args: object, **kw: object) -> None:
        since.append(record.read(folder, 7)["hold"]["since"])
        seen.append(("merge", order.ahead(later, ["a.txt"])))
        real_merge(pr, *args, **kw)  # type: ignore[arg-type]

    def ask(prompt: str, worktree: Path, seconds: float, env: Optional[dict] = None) -> Answer:
        if since:  # CI の失敗を直す間
            seen.append(("fix", order.ahead(later, ["a.txt"])))
        return real_ask(prompt, worktree, seconds, env)

    outside.merge, outside.ask = merge, ask  # type: ignore[method-assign]
    data = drive(repo, outside)
    assert (data["status"], data["repairs"]) == ("done", 1)
    assert seen == [("merge", [7]), ("fix", []), ("merge", [7])]  # 直す間だけ後の PR が先にマージできる
    assert since[0] == since[1]


def test_merge_の工程に着いた_PR_はマージまで押さえ_重なる_Issue_を待たせ_マージしたら外す(repo: Path) -> None:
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
    data = drive(repo, outside)
    assert data["status"] == "done"
    assert seen == [[7], []]  # 重なる #8 は待ち、重ならない #9 は待たない
    assert data["hold"] is None


class Merging(Fake):
    """2 本の PR が共有する GitHub の代わり。`merge` は起点のリポジトリへ実際にマージし、衝突すれば `Behind`。"""

    def __init__(
        self, main: Path, number: int, line: int, hub: Path, merging: threading.Event, waiting: threading.Event, merged: list[int]
    ):
        super().__init__(main)
        self.number, self.line, self.hub, self.merging, self.waiting, self.merged = number, line, hub, merging, waiting, merged

    def ask(self, prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
        answer_file = worktree / "a.txt"
        lines = [x for x in answer_file.read_text().splitlines() if not x.startswith(("<<<", "===", ">>>"))]
        lines[self.line] = f"#{self.number}"
        answer_file.write_text("\n".join(lines) + "\n")
        self.calls.append("ask")
        return Answer("要約", "題", Spend(0.5))

    def merge(self, pr: int, head: str, checks: object, seconds: float, interval: float, method: Optional[str] = None) -> None:
        self.calls.append("merge")
        if not self.merging.is_set():  # 先の PR が CI を待つ間に、後の PR が待つか、待たずにマージされる
            self.merging.set()
            assert self.waiting.wait(30)
        git(self.hub, "fetch", "-q")
        git(self.hub, "reset", "-q", "--hard", "origin/main")
        if git_adapter.Git(self.hub).attempt("merge", "--no-ff", "-m", "merge", head).returncode != 0:
            git(self.hub, "merge", "--abort")
            raise Behind("衝突している")
        git(self.hub, "push", "-q", "origin", "HEAD:main")
        self.merged.append(self.number)
        self.waiting.set()


@pytest.mark.parametrize(("line", "calls", "order_"), [(20, ["merge"], [8, 7]), (0, ["merge", "merge"], [7, 8])])
def test_ファイルの重なる_2_本を並行して流すと_衝突する後の_PR_だけが先の_PR_のマージを待ち_解き直さずにマージされる(
    repo: Path, monkeypatch: pytest.MonkeyPatch, line: int, calls: list[str], order_: list[int]
) -> None:
    """別の行なら衝突しないので、後の PR は待たずに、先の PR が CI を待つ間に先にマージされる（#6980）。"""
    (repo / "a.txt").write_text("".join(f"{n}\n" for n in range(21)))
    git(repo, "commit", "-qam", "長くする")
    git(repo, "push", "-q")
    hub = repo.parent / "hub"
    git(repo.parent, "clone", "-q", str(repo.parent / "origin.git"), str(hub))
    merged: list[int] = []
    shared = (hub, threading.Event(), threading.Event(), merged)

    def sleep(seconds: float) -> None:
        shared[2].set()
        time.sleep(0.05)

    _swap_sleep(monkeypatch, sleep)
    first, second = Merging(repo, 7, 0, *shared), Merging(repo, 8, line, *shared)
    with ThreadPoolExecutor(2) as pool:
        one = pool.submit(drive, repo, first, 7)
        assert shared[1].wait(30)
        two = pool.submit(drive, repo, second, 8)
        got = [one.result(60), two.result(60)]
    assert [d["status"] for d in got] == ["done", "done"]
    assert merged == order_  # 衝突する後の PR は追い越さない
    assert [c for c in first.calls if c == "merge"] == ["merge"]
    assert [c for c in second.calls if c == "merge"] == calls  # 同じ行なら先の PR の後に 1 回だけ解き、解き直さない
    assert [d["conflicts"] for d in got] == [0, len(calls) - 1]


def test_再実行した_PR_は列の最後に付き直す(tmp_path: Path) -> None:
    job = _job(tmp_path)
    old = "2026-12-13T00:00:00+00:00"
    job.save(hold={"pid": os.getpid(), "files": ["a.txt"], "since": old})
    order.claim_turn(job, ["a.txt"])
    assert job.data["hold"]["since"] == old
    job.save(hold={"pid": DEAD, "files": ["a.txt"], "since": old})
    order.claim_turn(job, ["a.txt"])
    assert job.data["hold"]["since"] > old


def test_新しいバージョンへの切り替えで起動し直した実行は_マージの順番の始めの時刻を保つ(
    repo: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """CI の失敗を直す前の境目で新しいバージョンへ切り替わり、別のプロセスとして起動し直しても列の位置を保つ（#6772）。"""
    newer = upgrade.Newer("12.0.1", "12.0.2", tmp_path / "12.0.2/bin/ndf")
    checks = iter([None] * 15 + [newer])  # merge の工程で CI が落ち、直す工程へ移る前に上がる
    monkeypatch.setattr(flow.upgrade, "installed_newer", lambda _main: next(checks, None))
    outside = Fake(repo)
    outside.merge_errors = [Failed("CI の e2e が落ちた", "ログ")]
    stopped = drive(repo, outside)
    assert (stopped["status"], stopped["relaunch"]["to"]) == ("stopped", "12.0.2")
    folder = repo / ".ndf/run"
    _put(folder, 7, hold={**stopped["hold"], "pid": DEAD})  # 起動し直した新しいプロセスから見ると、押さえは別のプロセスのもの
    monkeypatch.setattr(flow.upgrade, "installed_newer", lambda _main: None)
    since: list[str] = []
    again = Fake(repo)
    real_merge = again.merge

    def merge(pr: int, *args: object, **kw: object) -> None:
        since.append(record.read(folder, 7)["hold"]["since"])
        real_merge(pr, *args, **kw)  # type: ignore[arg-type]

    again.merge = merge  # type: ignore[method-assign]
    assert drive(repo, again)["status"] == "done"
    assert since == [stopped["hold"]["since"]]


def test_起動し直す間に重なる後の_PR_がマージを始めていれば_始めの時刻が早くてもその後にマージする(tmp_path: Path) -> None:
    """起動し直す間は押さえが効かず、後の PR が順番を待ち終えることがある。両方が同時にマージへ進まない（#6772）。"""
    old, later = "2026-12-13T00:00:00+00:00", "2026-12-13T01:00:00+00:00"
    _record(tmp_path, 8, ["a.txt"], since=later)
    job = _job(tmp_path)
    job.save(hold={"pid": DEAD, "files": ["a.txt"], "since": old, flow.RELAUNCHED: True})
    order.claim_turn(job, ["a.txt"])
    assert job.data["hold"]["since"] == old
    assert order.ahead(job, ["a.txt"]) == []  # 後の PR がまだマージを始めていなければ、先に押さえた方が先
    _put(tmp_path, 7, status="running", hold=job.data["hold"])
    assert order.ahead(_job(tmp_path, 8), ["a.txt"]) == [7]
    landing = _job(tmp_path, 8)
    order.start_landing(landing)
    flow.keep(landing)
    assert order.ahead(job, ["a.txt"]) == [8]  # マージを始めた後の PR を待つ


def test_起動し直した実行がロックへ書く押さえも同じ始めの時刻を保つ(repo: Path, tmp_path: Path) -> None:
    git(tmp_path, "clone", "-q", str(tmp_path / "origin.git"), str(tmp_path / "b"))
    ga, gb = git_adapter.Git(repo), git_adapter.Git(tmp_path / "b")
    a = _on_machine(tmp_path / "ra", ga, 8, "a")
    old = "2026-12-13T00:00:00+00:00"
    a.save(hold={"pid": DEAD, "files": ["a.txt"], "since": old, flow.RELAUNCHED: True})
    order.claim_turn(a, ["a.txt"])
    assert lock.read_turns(gb, "origin")[8].turn == {"since": old, "files": ["a.txt"]}


def test_マージで作り直すファイルは重なりに数えない(repo: Path) -> None:
    (repo / ".ndf/project.json").write_text(json.dumps({"workflow": {"regenerate": [{"paths": ["gen/*.md"], "command": "x"}]}}))
    git(repo, "commit", "-qam", "設定")
    git(repo, "push", "-q")
    git(repo, "checkout", "-q", "-b", "run/7")
    (repo / "gen").mkdir()
    for name in ("gen/a.md", "b.txt"):
        (repo / name).write_text("x\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "変更")
    job = _job(repo / ".ndf/run")
    job.main = repo
    job.data.update(worktree=str(repo), remote="origin", base="main")
    assert order.pr_files(job) == ["b.txt"]


def _on_machine(folder: Path, g: git_adapter.Git, number: int, who: str) -> flow.Job:
    job = _job(folder, number)
    taken = lock.take_lock(g, "origin", number, who).lock
    assert taken is not None
    job.held = lock.Held(g, "origin", taken)
    return job


def test_別のマシンの押さえもロックから読んで待ち_止まったら待たない(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    git(tmp_path, "clone", "-q", str(tmp_path / "origin.git"), str(tmp_path / "b"))
    ga, gb = git_adapter.Git(repo), git_adapter.Git(tmp_path / "b")
    a, b = _on_machine(tmp_path / "ra", ga, 8, "a"), _on_machine(tmp_path / "rb", gb, 7, "b")
    lock.renew(ga, "origin", a.held.lock)  # 同じマシンの queue が先に延ばしていても書ける
    order.claim_turn(a, ["a.txt"])
    assert (order.ahead(b, ["a.txt"]), order.ahead(b, ["b.txt"])) == ([8], [])

    hub = SimpleNamespace()
    monkeypatch.setattr(own_locks, "is_issue_closed", lambda *_: False)
    own_locks.tend_locks(ga, hub, "origin", {8: lock.read_locks(ga, "origin")[8]}, {8: {}})
    assert order.ahead(b, ["a.txt"]) == [8]  # 流している間は、queue が延ばしても残る
    own_locks.tend_locks(ga, hub, "origin", {8: lock.read_locks(ga, "origin")[8]}, {})
    assert order.ahead(b, ["a.txt"]) == []  # 落ちた ndf run の押さえは queue が消す

    order.claim_turn(a, ["a.txt"])
    a.data["status"] = "stopped"
    claims.unlock_finished([a], a.outside)
    assert order.ahead(b, ["a.txt"]) == [] and 8 in lock.read_locks(gb, "origin")  # 止まったら押さえだけ消える


def test_デフォルトブランチを直す_Issue_は順番を待たない(tmp_path: Path) -> None:
    _record(tmp_path, 509, ["a.txt"])
    order.hold_merges(tmp_path, 7, "落ちている")
    order.wait_turn(_job(tmp_path), ["a.txt"], 60, 60)  # 待てばテストが終わらない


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

    _swap_sleep(monkeypatch, sleep)
    order.wait_base(_job(tmp_path), 5)
    assert sleeps == [5]


def test_止めを書いたプロセスが死んでいれば止めは効かない(tmp_path: Path) -> None:
    order.hold_merges(tmp_path, 900, "落ちている")
    held = json.loads((tmp_path / order.BASE_HOLD).read_text())
    (tmp_path / order.BASE_HOLD).write_text(json.dumps({**held, "pid": DEAD}))
    assert order.merges_held(tmp_path, 7) is None


def test_pid_が別のプロセスに使い回されていれば_止めも押さえも効かない(tmp_path: Path) -> None:
    order.hold_merges(tmp_path, 900, "落ちている")
    held = json.loads((tmp_path / order.BASE_HOLD).read_text())
    assert order.merges_held(tmp_path, 7) == "落ちている"  # 書いたプロセスのままなら効く
    (tmp_path / order.BASE_HOLD).write_text(json.dumps({**held, "start": "1"}))  # 同じ pid で開始時刻が違う
    assert order.merges_held(tmp_path, 7) is None
    _put(tmp_path, 509, status="running", hold={"pid": os.getpid(), "start": "1", "files": ["a.txt"], "since": "2026-12-13T00:00:00+00:00"})
    assert order.ahead(_job(tmp_path), ["a.txt"]) == []


def test_別のホストの止めは_同じマシンなら作り直す前のコンテナとして効かず_ほかのマシンなら効く(tmp_path: Path) -> None:
    order.hold_merges(tmp_path, 900, "落ちている")
    held = json.loads((tmp_path / order.BASE_HOLD).read_text())
    (tmp_path / order.BASE_HOLD).write_text(json.dumps({**held, "host": "old-container"}))
    assert order.merges_held(tmp_path, 7) is None
    (tmp_path / order.BASE_HOLD).write_text(json.dumps({**held, "host": "elsewhere", "machine": "other-machine"}))
    assert order.merges_held(tmp_path, 7) == "落ちている"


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
    _swap_sleep(monkeypatch, sleep)
    data = drive(repo, outside)
    assert data["status"] == "done" and len(merged) == 1


def test_順番を待つ間に自分の_PR_が外でマージされたら_待つのをやめてマージ済みとして工程を終える(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """先の #509 はマージされないまま。待つ間の本文の書き換えでも、マージ済みの実装をやり直さない（#6790）。"""
    folder, merged, sleeps = repo / ".ndf/run", [False], []

    class Outer(Fake):
        def pull_merged(self, pr: int) -> bool:
            return merged[0]

        def issue(self, number: int) -> dict:
            found = super().issue(number)
            return {**found, "body": found["body"] + "\n書き足した前提\n"} if merged[0] else found

    def sleep(seconds: float) -> None:  # 1 回待つ間に、人が gh pr merge でマージする
        sleeps.append(seconds)
        merged[0] = True

    _record(folder, 509, ["a.txt"])
    _swap_sleep(monkeypatch, sleep)
    outside = Outer(repo)
    data = drive(repo, outside)
    assert (data["status"], data["hold"], data["waiting"]) == ("done", None, None)
    assert len(sleeps) == 1 and outside.calls.count("merge") == 1  # マージの口は、先頭が入ったことを確かめて返るだけ
    assert outside.calls.count("ask") == 1


def test_デフォルトブランチの直しを待つ間に自分の_PR_が外でマージされても_待つのをやめる(tmp_path: Path) -> None:
    order.hold_merges(tmp_path, 900, "落ちている")
    assert order.wait_base(_job(tmp_path), 60, lambda: True) is True  # 待てばテストが終わらない


def _in_line(folder: Path, number: int, hour: int) -> flow.Job:
    """マージの列に、押さえた時刻の順に並ぶ Issue。"""
    _record(folder, number, ["a.txt"], since=f"2026-12-13T{hour:02}:00:00+00:00")
    return _job(folder, number)


def test_先頭へ移した_Issue_は先に押さえた相手より先にマージし_マージを始めた相手は追い越さない(tmp_path: Path) -> None:
    landing, second, urgent = (_in_line(tmp_path, n, n) for n in (1, 2, 3))
    order.start_landing(landing)
    flow.keep(landing)
    assert order.ahead(urgent, ["a.txt"]) == [1, 2]
    assert order.move_first(urgent) is None
    assert order.ahead(urgent, ["a.txt"]) == [1]  # マージを始めた #1 は待つ
    assert order.ahead(second, ["a.txt"]) == [1, 3]
    order.claim_turn(urgent, ["a.txt"])  # 押さえ直しても位置を保つ
    assert order.ahead(second, ["a.txt"]) == [1, 3]
    assert order.move_first(second) is None  # 後から移した方が先頭になる
    assert order.ahead(urgent, ["a.txt"]) == [1, 2]
    order.drop_turn(urgent)
    assert not order._first_path(tmp_path, 3).exists()


def test_列の順を変えられなければ_移さずに理由を返す(tmp_path: Path) -> None:
    first, last = _in_line(tmp_path, 1, 1), _in_line(tmp_path, 2, 2)
    assert "もう先頭" in str(order.move_first(first))
    assert "列にいない" in str(order.move_first(_job(tmp_path, 9)))
    order.start_landing(first)
    flow.keep(first)
    assert "もうマージを始めている" in str(order.move_first(first))
    assert "#1 はもうマージを始めたので追い越さない" in str(order.move_first(last))
    assert order.ahead(last, ["a.txt"]) == [1]
    assert not (tmp_path / order.FIRST).exists()


def test_計画が先頭へ移すと_ほかのマシンの相手も_移した_Issue_が待つ間にロックへ書いた順に従う(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(own_locks.git.Git, "remote_repo", lambda _self: "o/r")
    git(tmp_path, "clone", "-q", str(tmp_path / "origin.git"), str(tmp_path / "b"))
    ga, gb = git_adapter.Git(repo), git_adapter.Git(tmp_path / "b")
    other, urgent = _on_machine(tmp_path / "ra", ga, 8, "a"), _on_machine(tmp_path / "rb", gb, 7, "b")
    order.claim_turn(other, ["a.txt"])
    time.sleep(1.1)  # 押さえた時刻は秒までしか持たない
    urgent.data.update(status="running")
    order.claim_turn(urgent, ["a.txt"])
    flow.keep(urgent)
    assert (order.ahead(urgent, ["a.txt"]), order.ahead(other, ["a.txt"])) == ([8], [])
    assert own_locks.move_issue_first(gb, tmp_path / "rb", tmp_path / "b", 7) is None
    assert order.ahead(urgent, ["a.txt"]) == []
    order._share_place(urgent, [])
    assert order.ahead(other, ["a.txt"]) == [7]


def test_順番を待つ間に新しいバージョンが入ったら_待つのをやめて切り替わり_起動し直しても列の位置を保つ(
    repo: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """工程の境目を待たずに切り替わる。失敗として直しに回さない（#6812）。"""
    folder, newer = repo / ".ndf/run", upgrade.Newer("12.0.1", "12.0.2", tmp_path / "12.0.2/bin/ndf")
    installed: list[Optional[upgrade.Newer]] = [None]
    monkeypatch.setattr(flow.upgrade, "installed_newer", lambda _main: installed[0])
    _record(folder, 509, ["a.txt"])
    _swap_sleep(monkeypatch, lambda _seconds: installed.__setitem__(0, newer))  # 1 回待つ間に入る
    outside = Fake(repo)
    stopped = drive(repo, outside)
    assert (stopped["status"], stopped["step"], stopped["relaunch"]) == ("stopped", "merge", newer.fields())
    assert (stopped["waiting"], stopped["repairs"], "merge" in outside.calls) == (None, 0, False)
    row = next(r for r in step_progress.step_rows(stopped, stopped["status"]) if r["id"] == "merge")
    assert (row["state"], row["retries"]) == (step_progress.PENDING, 0)  # 進み具合に失敗と出さない

    installed[0] = None  # 新しいバージョンで起動し直した別のプロセス
    _put(folder, 7, hold={**stopped["hold"], "pid": DEAD})
    _put(folder, 509, status="done", hold=None)
    _record(folder, 510, ["a.txt"], since="2999-01-01T00:00:00+00:00")  # 後から押さえた PR は待たない
    again = Fake(repo)
    since: list[str] = []
    real_merge = again.merge

    def merge(pr: int, *args: object, **kw: object) -> None:
        since.append(record.read(folder, 7)["hold"]["since"])
        real_merge(pr, *args, **kw)  # type: ignore[arg-type]

    again.merge = merge  # type: ignore[method-assign]
    assert drive(repo, again)["status"] == "done"
    assert since == [stopped["hold"]["since"]]


def _mutual(folder: Path, number: int, other: int, said: list[str]) -> flow.Job:
    """自分から見ると先の `other` が、違う順を読んで自分を待っている列の Issue `number`。"""
    _record(folder, other, ["a.txt"])
    _put(folder, other, waiting={"kind": order.TURN, "issues": [number], "since": "2026-12-13T00:00:00+00:00"})
    job = _in_line(folder, number, 5)
    job.say = said.append  # type: ignore[method-assign]
    return job


def test_互いに待つ形が続いたら_番号の小さい方は待つのをやめて進む(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    said: list[str] = []
    sleeps: list[float] = []
    job = _mutual(tmp_path, 7, 509, said)
    _swap_sleep(monkeypatch, sleeps.append)
    assert order.wait_turn(job, ["a.txt"], 7200, 30) is order.Turn.MINE
    assert len(sleeps) == order.MUTUAL_READS - 1  # 上限の秒まで待たない
    assert any("#509 と互いに" in text for text in said) and job.data["waiting"] is None


def test_互いに待つ形が続いたら_番号の大きい方は一度だけ知らせて相手を待つ(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    said: list[str] = []
    sleeps: list[float] = []
    job = _mutual(tmp_path, 900, 509, said)

    def sleep(seconds: float) -> None:  # 知らせた後に、相手がマージされる
        sleeps.append(seconds)
        if len(sleeps) == order.MUTUAL_READS + 2:
            _put(tmp_path, 509, status="done", hold=None)

    _swap_sleep(monkeypatch, sleep)
    order.wait_turn(job, ["a.txt"], 7200, 30)
    assert len(sleeps) == order.MUTUAL_READS + 2
    assert len([text for text in said if "#509 と互いに" in text]) == 1


def test_互いに待つ相手のほかに先の_Issue_があれば_それは待つ(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    job = _mutual(tmp_path, 7, 509, [])
    _record(tmp_path, 510, ["a.txt"])
    waits: list[list[int]] = []

    def sleep(_seconds: float) -> None:
        waits.append(job.data["waiting"]["issues"])
        if len(waits) == order.MUTUAL_READS:
            _put(tmp_path, 510, status="done", hold=None)

    _swap_sleep(monkeypatch, sleep)
    order.wait_turn(job, ["a.txt"], 7200, 30)
    assert waits == [[509, 510], [509, 510], [510]]


def test_ほかのマシンの相手とも_ロックに書いた待つ相手で互いに待つ形を見分ける(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git(tmp_path, "clone", "-q", str(tmp_path / "origin.git"), str(tmp_path / "b"))
    other = _on_machine(tmp_path / "ra", git_adapter.Git(repo), 8, "a")
    mine = _on_machine(tmp_path / "rb", git_adapter.Git(tmp_path / "b"), 7, "b")
    order.claim_turn(other, ["a.txt"])
    order._share_place(other, [7])
    mine.data["hold"] = {"pid": os.getpid(), "files": ["a.txt"], "since": "2999-01-01T00:00:00+00:00"}
    sleeps: list[float] = []
    _swap_sleep(monkeypatch, sleeps.append)
    order.wait_turn(mine, ["a.txt"], 7200, 30)
    assert len(sleeps) == order.MUTUAL_READS - 1
