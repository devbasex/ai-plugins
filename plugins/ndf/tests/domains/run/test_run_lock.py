"""マシン間の Issue の簡易ロック（#5926）: 同時に掛けると 1 台だけが取れ、流し終わると外れ、期限の切れたロックは別のマシンが取り直せる。

保存先は bare のリポジトリ（GitHub の代わり）で、2 台のマシンはそれぞれの clone とマシンの名前で表す。"""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
import tenacity
from ndf.adapters import git as git_adapter
from ndf.domains.queue import run_progress
from ndf.domains.queue.shape import FINISHED
from ndf.domains.run import flow, keeping, lock, outcome, owners, ref_notes, report
from ndf.domains.run.outside import Outside

from .conftest import git

T0 = datetime(2026, 12, 14, tzinfo=timezone.utc)


def _clone(repo: Path, name: str) -> git_adapter.Git:
    other = repo.parent / name
    git(repo.parent, "clone", "-q", str(repo.parent / "origin.git"), str(other))
    return git_adapter.Git(other)


def test_2_台が同時に掛けると_1_台だけが取れ_負けた側はオーナーを知る(repo: Path) -> None:
    machines = {"a": git_adapter.Git(repo), "b": _clone(repo, "b")}
    met = threading.Barrier(2, timeout=10)
    got: dict[str, lock.Got] = {}

    def take(who: str) -> None:
        met.wait()
        got[who] = lock.take_lock(machines[who], "origin", 7, who, T0)

    threads = [threading.Thread(target=take, args=(w,)) for w in machines]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    winners = [w for w, g in got.items() if g.lock is not None]
    assert len(winners) == 1
    loser = next(w for w in machines if w not in winners)
    assert got[loser].holder is not None and got[loser].holder.machine == winners[0]
    assert lock.read_locks(machines[loser], "origin")[7].machine == winners[0]


def test_期限の切れたロックは別のマシンが取り直し_前のオーナーは延ばせない(repo: Path) -> None:
    a, b = git_adapter.Git(repo), _clone(repo, "b")
    mine = lock.take_lock(a, "origin", 7, "a", T0).lock
    assert mine is not None
    life = timedelta(seconds=lock.limits.seconds(lock.LIMIT))
    assert lock.take_lock(b, "origin", 7, "b", T0 + life / 2).lock is None  # 期限の中は取れない
    taken = lock.take_lock(b, "origin", 7, "b", T0 + life * 2)
    assert taken.lock is not None and taken.took_over is not None and taken.took_over.machine == "a"
    assert lock.renew(a, "origin", mine, T0 + life * 2) is None  # 上書きしない
    assert lock.read_locks(a, "origin")[7].machine == "b"
    assert "前のオーナー: a" in lock.took_over_text(taken.took_over, "b")


def test_延ばすと期限が進み_外すと別のマシンが取り直しでなく掛けられる(repo: Path) -> None:
    a, b = git_adapter.Git(repo), _clone(repo, "b")
    first = lock.take_lock(a, "origin", 7, "a", T0).lock
    assert first is not None
    life = timedelta(seconds=lock.limits.seconds(lock.LIMIT))
    later = lock.renew(a, "origin", first, T0 + life / 2)
    assert later is not None and later.expires > first.expires
    assert set(lock.running_elsewhere(lock.read_locks(b, "origin"), "b", T0 + life * 1.25)) == {7}  # 元の期限の後でも、延ばした期限の中
    assert lock.unlock(a, "origin", later)
    assert lock.read_locks(b, "origin") == {}
    again = lock.take_lock(b, "origin", 7, "b", T0)
    assert again.lock is not None and again.took_over is None


def test_工程の境目で今の工程と時刻をロックに書き_queue_が先に延ばしていても失わない(repo: Path) -> None:
    g, b = git_adapter.Git(repo), _clone(repo, "b")
    taken = lock.take_lock(g, "origin", 7, "a", T0).lock
    assert taken is not None and taken.step is None
    job = flow.Job(7, repo / ".ndf/run", repo, None, {"step": "check"}, lock.Held(g, "origin", taken))  # type: ignore[arg-type]
    lock.renew(g, "origin", taken, T0 + timedelta(minutes=5))
    keeping.keep_lock(job)
    seen = lock.read_locks(b, "origin")[7]
    assert job.held is not None and seen == job.held.lock
    assert seen.step == "check" and seen.progressed_at is not None and seen.progressed_at > T0.isoformat()


def test_期限の形が壊れたロックは期限切れとして扱い_ほかのロックの読み書きを止めない(repo: Path) -> None:
    a, b = git_adapter.Git(repo), _clone(repo, "b")
    for number, expires in ((5, "2999-01-01T00:00:00"), (6, "あした")):  # タイムゾーンが無い・ISO でない
        broken = lock._lock_commit(a, lock.Lock(number, "", "x", T0.isoformat(), expires), None)
        assert lock._push_lock(a, "origin", number, broken.sha, "")
    assert lock.take_lock(a, "origin", 7, "a", T0).lock is not None
    found = lock.read_locks(b, "origin")
    assert set(lock.running_elsewhere(found, "b", T0)) == {7}
    assert lock.read_turns(b, "origin") == {}
    assert lock.take_lock(b, "origin", 5, "b", T0).took_over is not None  # 壊れたロックは取り直せる


def _reject_pushes(repo: Path) -> None:
    hook = repo.parent / "origin.git/hooks/pre-receive"
    hook.write_text("#!/bin/sh\necho 'ロックの書き込みを断った理由' >&2\nexit 1\n")
    hook.chmod(0o755)


def test_ロックの_push_が断られたら_git_の出力を止まりの理由に残す(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lock.tenacity, "wait_fixed", lambda _seconds: tenacity.wait_none())
    _reject_pushes(repo)
    with pytest.raises(lock.LockError, match="ロックの書き込みを断った理由"):
        lock.take_lock(git_adapter.Git(repo), "origin", 7, "a", T0)


def test_ロックを延ばせなければ成功にせず_工程を始めずに理由を添えて止まる(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lock.tenacity, "wait_fixed", lambda _seconds: tenacity.wait_none())
    g = git_adapter.Git(repo)
    taken = lock.take_lock(g, "origin", 7, "a", T0).lock
    assert taken is not None
    _reject_pushes(repo)
    with pytest.raises(lock.LockError, match="ロックの書き込みを断った理由"):
        lock.renew(g, "origin", taken, T0 + timedelta(minutes=5))
    job = flow.Job(7, repo / ".ndf/run", repo, None, {"step": "check"}, lock.Held(g, "origin", taken))  # type: ignore[arg-type]
    with pytest.raises(flow.Failed, match="ロックを延ばせない"):
        keeping.keep_lock(job)
    git(repo, "remote", "set-url", "origin", str(repo.parent / "無い.git"))  # 保存先に届かないときも同じ
    with pytest.raises(flow.Failed, match="ロックを延ばせない"):
        keeping.keep_lock(job)


def _run_all(repo: Path, monkeypatch: pytest.MonkeyPatch, numbers: list[int], finish: Any) -> list[flow.Job]:
    from ndf.domains.run import advance
    from ndf.domains.run import cli as run_cli

    from .test_run import Fake

    monkeypatch.setattr(advance, "Outside", lambda main, name, tools, account=None: Fake(main))
    monkeypatch.setattr(run_cli.git.Git, "remote_repo", lambda self: "o/r")
    monkeypatch.setattr(run_cli.flow, "run", lambda job, *_: finish(job))
    return advance.run_all(numbers, 2, repo)


def test_ndf_run_は工程の間だけロックを掛け_done_で外し_止まれば掛けたまま(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(lock.MACHINE_ENV, "a")
    seen: dict[int, set[int]] = {}
    met = threading.Barrier(2, timeout=10)

    def finish(job: flow.Job) -> None:
        met.wait()  # 2 件とも流し始めてから読む
        seen[job.number] = set(lock.read_locks(git_adapter.Git(repo), "origin"))
        job.data["status"] = flow.DONE if job.number == 7 else flow.STOPPED

    _run_all(repo, monkeypatch, [7, 8], finish)
    assert seen[7] >= {7, 8}  # 流している間は掛かっている
    assert set(lock.read_locks(git_adapter.Git(repo), "origin")) == {8}  # done の 7 は外れ、止まった 8 は掛けたまま


def test_期限の切れたロックが多数あっても_空きの数だけ取り直し_取ったらすぐ流す(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    b, old = _clone(repo, "b"), datetime(2020, 1, 1, tzinfo=timezone.utc)
    numbers = list(range(1, 7))
    for number in numbers:
        assert lock.take_lock(b, "origin", number, "b", old).lock is not None
    monkeypatch.setenv(lock.MACHINE_ENV, "a")
    seen: list[tuple[set[int], bool]] = []
    guard = threading.Lock()

    def finish(job: flow.Job) -> None:
        with guard:
            mine = {n for n, held in lock.read_locks(b, "origin").items() if held.machine == "a"}
            seen.append((mine, job.number in mine))
        job.data["status"] = flow.DONE

    _run_all(repo, monkeypatch, numbers, finish)  # 同時に流す数は 2
    assert len(seen) == 6 and all(len(mine) <= 2 and here for mine, here in seen)
    assert lock.read_locks(b, "origin") == {}


def test_外すときの読み取りが並行する_fetch_とぶつかっても_やり直してロックを外す(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lock.tenacity, "wait_fixed", lambda _seconds: tenacity.wait_none())
    g = git_adapter.Git(repo)
    held = lock.take_lock(g, "origin", 7, "a", T0).lock
    assert held is not None
    fetch_all, races = ref_notes.fetch_all, ["cannot lock ref 'refs/ndf/lock/7': is at 1 but expected 2"]

    def racing(*args: Any) -> Any:
        if races:
            raise ref_notes.NoteError(races.pop())
        return fetch_all(*args)

    monkeypatch.setattr(ref_notes, "fetch_all", racing)
    assert owners.release(g, "origin", held)
    assert lock.read_locks(g, "origin") == {}


def test_閉じた_Issue_の期限の切れたロックは_取り直さない(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    b, old = _clone(repo, "b"), datetime(2020, 1, 1, tzinfo=timezone.utc)
    theirs = lock.take_lock(b, "origin", 7, "b", old).lock
    monkeypatch.setenv(lock.MACHINE_ENV, "a")
    monkeypatch.setattr(Outside, "issue_closed", lambda self, number: True)
    monkeypatch.setattr(lock, "take_lock", lambda *_: pytest.fail("閉じた Issue のロックを取った"))
    ran: list[int] = []
    jobs = _run_all(repo, monkeypatch, [7], lambda job: ran.append(job.number))
    assert (ran, jobs[0].data["status"]) == ([], flow.CLOSED)
    assert lock.read_locks(b, "origin") == {7: theirs}


def test_ndf_run_は他のマシンが流している_Issue_を進めず_理由を残して止まる(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert lock.take_lock(_clone(repo, "b"), "origin", 7, "b").lock is not None
    monkeypatch.setenv(lock.MACHINE_ENV, "a")
    ran: list[int] = []
    jobs = _run_all(repo, monkeypatch, [7], lambda job: ran.append(job.number))
    assert ran == []
    assert jobs[0].data["status"] == flow.STOPPED and "他のマシン b が流している" in jobs[0].data["reason"]


def test_別のマシンが流し終えて閉じた_Issue_は_ロックが外れても流れず_ロックとラベルを残さない(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    b = _clone(repo, "b")
    theirs = lock.take_lock(b, "origin", 7, "b").lock
    assert theirs is not None
    assert lock.unlock(b, "origin", theirs)  # 別のマシンが Issue を閉じてロックを外した
    monkeypatch.setenv(lock.MACHINE_ENV, "a")
    monkeypatch.setattr(Outside, "issue_closed", lambda self, number: number == 7)
    marks: list[tuple[int, bool]] = []
    monkeypatch.setattr(Outside, "mark_running", lambda self, number, who, on: marks.append((number, on)))
    ran: list[int] = []

    def finish(job: flow.Job) -> None:
        ran.append(job.number)
        job.data["status"] = flow.DONE

    jobs = _run_all(repo, monkeypatch, [7, 8], finish)
    assert ran == [8]
    assert lock.read_locks(git_adapter.Git(repo), "origin") == {}
    assert marks == [(8, True), (8, False)]  # 閉じた 7 にはラベルを付けない
    assert jobs[0].data["status"] == flow.CLOSED
    rows = report.progress_rows(repo / ".ndf/run", [7])
    assert run_progress.read_states(rows, [7], lambda n: False)[7][0] in FINISHED  # queue は記録から終わったものとして読む


def test_前に止まった_Issue_が閉じていれば_掛けたままのロックとラベルを外す(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(lock.MACHINE_ENV, "a")
    marks: list[bool] = []
    monkeypatch.setattr(Outside, "mark_running", lambda self, number, who, on: marks.append(on))

    def stop(job: flow.Job) -> None:
        job.save(status=flow.STOPPED, reason="検査が落ちた", step="check", pr=70)
        flow.keep(job)

    _run_all(repo, monkeypatch, [7], stop)
    monkeypatch.setattr(Outside, "issue_closed", lambda self, number: True)
    monkeypatch.setattr(Outside, "pull_merged", lambda self, pr: False)
    ran: list[int] = []
    _run_all(repo, monkeypatch, [7], lambda job: ran.append(job.number))
    assert (ran, marks) == ([], [True, False])
    assert lock.read_locks(git_adapter.Git(repo), "origin") == {}
    monkeypatch.setattr(Outside, "pull_merged", lambda self, pr: True)  # 自分の PR のマージで閉じたなら、残りの片付けへ進む
    _run_all(repo, monkeypatch, [7], lambda job: ran.append(job.number))
    assert (ran, marks) == ([7], [True, False])


def test_落ちたままの前の回があっても_閉じた_Issue_の記録は_skipped_closed_になる(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    job = flow.Job(7, repo / ".ndf/run", repo, None, flow.first_record(7))  # type: ignore[arg-type]
    saved: list[str] = []

    def keep(kept: flow.Job) -> None:  # 1 回目は前の回の記録で終わる
        saved.append(kept.data["status"])
        if len(saved) == 1:
            kept.data = {**kept.data, "status": flow.RUNNING}

    monkeypatch.setattr(flow, "keep", keep)
    flow.skip_closed(job)
    assert (saved, job.data["status"]) == ([flow.CLOSED, flow.CLOSED], flow.CLOSED)


def test_ロックの保存先に届かなければ_Issue_を流さず_理由を記録に残す(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:

    git(repo, "remote", "set-url", "origin", str(repo.parent / "無い.git"))
    monkeypatch.setattr(lock.tenacity, "wait_fixed", lambda _seconds: tenacity.wait_none())
    ran: list[int] = []
    (job,) = _run_all(repo, monkeypatch, [7], lambda job: ran.append(job.number))
    assert ran == []
    item = outcome.job_item(job)  # 工程を始める前の止まりも、結果の行にできる
    assert (item["result"], item["step"]) == (flow.STOPPED, "claim") and "ロックを掛けられないので進めない" in item["reason"]
    (row,) = report.progress_rows(repo / ".ndf/run", [7])
    assert (row["result"], row["reason"]) == (flow.STOPPED, item["reason"])


def test_ロックの一時的な失敗は_やり直して取る(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real, failures = lock._fetch_locks, [lock.LockError("届かない")]

    def flaky(g: git_adapter.Git, remote: str) -> dict[int, lock.Lock]:
        if failures:
            raise failures.pop()
        return real(g, remote)

    monkeypatch.setattr(lock, "_fetch_locks", flaky)
    monkeypatch.setattr(lock.tenacity, "wait_fixed", lambda _seconds: tenacity.wait_none())
    assert lock.take_lock(git_adapter.Git(repo), "origin", 7, "a", T0).lock is not None


def test_版上げのロックは_マシンをまたいで_1_つだけ取れ_終わると外れる(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    b = _clone(repo, "b").workdir()
    monkeypatch.setenv(lock.MACHINE_ENV, "a")
    with lock.hold_release(repo) as held:
        assert lock.read_locks(held.g, "origin") == {}  # Issue のロックには混ぜない
        with pytest.raises(lock.LockError, match="このマシンの別のプロセス"), lock.hold_release(repo):
            pytest.fail("同じマシンの 2 本目が走った")
        monkeypatch.setenv(lock.MACHINE_ENV, "b")
        with pytest.raises(lock.LockError, match="他のマシン a が版上げを進めている"), lock.hold_release(b):
            pytest.fail("別のマシンの 2 本目が走った")
        assert held.keep()
    with lock.hold_release(b):
        pass


def test_棚卸しのロックは_マシンをまたいで_1_つだけ取れ_版上げとも_Issue_とも混ざらない(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    b = _clone(repo, "b").workdir()
    monkeypatch.setenv(lock.MACHINE_ENV, "a")
    with lock.hold_stocktake(repo) as held, lock.hold_release(repo):  # 版上げと棚卸しは別のロック（#6439）
        assert lock.read_locks(held.g, "origin") == {}
        monkeypatch.setenv(lock.MACHINE_ENV, "b")
        with pytest.raises(lock.LockError, match="他のマシン a が棚卸しを進めている"), lock.hold_stocktake(b):
            pytest.fail("別のマシンの 2 本目が走った")
    with lock.hold_stocktake(b):
        pass


def test_issue_6648_ほかのマシンか同じマシンの別のプロセスが持つ版上げのロックは_Busy_で断り_外れたかを読める(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    b = _clone(repo, "b").workdir()
    monkeypatch.setenv(lock.MACHINE_ENV, "a")
    assert lock.release_busy(repo) is False
    with lock.hold_release(repo) as held:
        held.keep("tag")
        with pytest.raises(lock.Busy, match="このマシンの別のプロセス") as here, lock.hold_release(repo):
            pytest.fail("同じマシンの 2 本目が走った")
        assert here.value.holder is not None and here.value.holder.step == "tag"  # オーナーの工程を添える
        assert lock.release_busy(repo) is True
        monkeypatch.setenv(lock.MACHINE_ENV, "b")
        with pytest.raises(lock.Busy, match="他のマシン a") as there, lock.hold_release(b):
            pytest.fail("別のマシンの 2 本目が走った")
        assert there.value.holder is not None and there.value.holder.machine == "a"
        assert (lock.release_busy(b), lock.stocktake_busy(b)) == (True, False)  # 棚卸しのロックとは混ざらない
    assert (lock.release_busy(b), lock.release_busy(repo)) == (False, False)
