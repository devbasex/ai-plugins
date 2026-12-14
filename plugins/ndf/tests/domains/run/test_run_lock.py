"""マシン間の Issue の簡易ロック（#5926）: 同時に掛けると 1 台だけが取れ、流し終わると外れ、期限の切れたロックは別のマシンが取り直せる。

保存先は bare のリポジトリ（GitHub の代わり）で、2 台のマシンはそれぞれの clone とマシンの名前で表す。"""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from ndf.adapters import git as git_adapter
from ndf.domains.run import flow, lock, steps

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
    assert lock.take_lock(b, "origin", 7, "b", T0 + timedelta(hours=1)).lock is None  # 期限の中は取れない
    taken = lock.take_lock(b, "origin", 7, "b", T0 + timedelta(hours=3))
    assert taken.lock is not None and taken.took_over is not None and taken.took_over.machine == "a"
    assert lock.renew(a, "origin", mine, T0 + timedelta(hours=3)) is None  # 上書きしない
    assert lock.read_locks(a, "origin")[7].machine == "b"
    assert "前のオーナー: a" in lock.took_over_text(taken.took_over, "b")


def test_延ばすと期限が進み_外すと別のマシンが取り直しでなく掛けられる(repo: Path) -> None:
    a, b = git_adapter.Git(repo), _clone(repo, "b")
    first = lock.take_lock(a, "origin", 7, "a", T0).lock
    assert first is not None
    later = lock.renew(a, "origin", first, T0 + timedelta(hours=1))
    assert later is not None and later.expires > first.expires
    assert lock.running_elsewhere(lock.read_locks(b, "origin"), "b", T0 + timedelta(hours=2, minutes=30)) == {7: "a"}  # 延ばした期限の中
    assert lock.unlock(a, "origin", later)
    assert lock.read_locks(b, "origin") == {}
    again = lock.take_lock(b, "origin", 7, "b", T0)
    assert again.lock is not None and again.took_over is None


def _run_all(repo: Path, monkeypatch: pytest.MonkeyPatch, numbers: list[int], finish: Any) -> list[flow.Job]:
    from ndf.domains.run import cli as run_cli

    from .test_run import Fake

    monkeypatch.setattr(run_cli, "Outside", lambda main, name, tools, account=None: Fake(main))
    monkeypatch.setattr(run_cli.git.Git, "remote_repo", lambda self: "o/r")
    monkeypatch.setattr(run_cli.flow, "run", lambda job, *_: finish(job))
    return run_cli._run_all(numbers, 2, repo)


def test_ndf_run_は工程の間だけロックを掛け_done_で外し_止まれば掛けたまま(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(lock.MACHINE_ENV, "a")
    seen: dict[int, set[int]] = {}

    def finish(job: flow.Job) -> None:
        seen[job.number] = set(lock.read_locks(git_adapter.Git(repo), "origin"))
        job.data["status"] = flow.DONE if job.number == 7 else flow.STOPPED

    _run_all(repo, monkeypatch, [7, 8], finish)
    assert seen[7] >= {7, 8}  # 流している間は掛かっている
    assert set(lock.read_locks(git_adapter.Git(repo), "origin")) == {8}  # done の 7 は外れ、止まった 8 は掛けたまま


def test_ndf_run_は他のマシンが流している_Issue_を進めず_理由を残して止まる(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert lock.take_lock(_clone(repo, "b"), "origin", 7, "b").lock is not None
    monkeypatch.setenv(lock.MACHINE_ENV, "a")
    ran: list[int] = []
    jobs = _run_all(repo, monkeypatch, [7], lambda job: ran.append(job.number))
    assert ran == []
    assert jobs[0].data["status"] == flow.STOPPED and "他のマシン b が流している" in jobs[0].data["reason"]


def test_ロックを取り直した_Issue_は_push_済みのブランチから作業場所を作る(repo: Path) -> None:
    git(repo, "checkout", "-q", "-b", "run/7")
    (repo / "b.txt").write_text("前のマシンの作業\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "途中")
    git(repo, "push", "-q", "origin", "run/7")
    git(repo, "checkout", "-q", "main")
    job = flow.Job(7, repo / ".ndf/run", repo, None, {"took_over": {"machine": "b"}})  # type: ignore[arg-type]
    assert steps._start_point(git_adapter.Git(repo), job, "origin", "main", "run/7") == "origin/run/7"
    job.data = {}
    assert steps._start_point(git_adapter.Git(repo), job, "origin", "main", "run/7") == "origin/main"
