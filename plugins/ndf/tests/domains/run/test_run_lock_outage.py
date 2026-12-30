"""GitHub に届かない間のロックの延長（#7457）: `ndf run` は戻るまで待って続き（#7640）、版上げは期限の中で戻れば続く。
取り直されていれば・一時の失敗でなければ止まる。

時刻は偽の時計で進める（本物の時間を待たない）。保存先は bare のリポジトリで、ロックの ref の読み書きだけを落とす。"""

from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from ndf.adapters import git as git_adapter
from ndf.contracts import limits
from ndf.domains.run import flow, halt, keeping, lock, outage, pulse
from ndf.domains.run import release as run_release
from ndf.domains.run.outside import Answer

from . import test_run_release
from .test_run import Fake
from .test_run_pulse import Clock, _drive

made = test_run_release.made  # 1.2.3 を出した後のリポジトリと偽の GitHub
LIFE = limits.seconds(lock.LIMIT)
UNRESOLVED = "fatal: unable to access 'https://github.com/o/r/': Could not resolve host: github.com"
DENIED = "remote: Permission to o/r.git denied to someone.\nfatal: unable to access: The requested URL returned error: 403"


class Network:
    """ロックの保存先への経路。`fail` から `seconds` 秒の間、ロックの ref の読み書きが `stderr` で落ちる。`waits` はロックを延ばし直すまでに待った秒。"""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.clock, self.until, self.stderr, self.waits = Clock(monkeypatch), 0.0, "", list[float]()
        real = git_adapter.Git.attempt

        def attempt(g: git_adapter.Git, *args: Any, **options: Any) -> Any:
            if args[0] in ("push", "fetch") and any(lock.PREFIX in str(a) for a in args) and self.clock.elapsed < self.until:
                return git_adapter.Completed(128, "", self.stderr)
            return real(g, *args, **options)

        def wait_until(check: Any, deadline: float) -> bool:
            self.sleep(deadline - time.monotonic())
            return bool(check())

        monkeypatch.setattr(git_adapter.Git, "attempt", attempt)
        monkeypatch.setattr(flow.halt, "wait_until", wait_until)
        monkeypatch.setattr(outage, "is_connected", lambda *_: self.clock.elapsed >= self.until)
        monkeypatch.setattr(lock, "time", SimpleNamespace(sleep=self.sleep))  # 裏のスレッドの待ちは進めない

    def sleep(self, seconds: float) -> None:
        self.waits.append(seconds)
        self.clock.elapsed += seconds

    def fail(self, seconds: float, stderr: str = UNRESOLVED) -> None:
        self.until, self.stderr = self.clock.elapsed + seconds, stderr


class Cut(Fake):
    """build の工程（`ask`）が終わる所から `seconds` 秒、ロックの保存先に届かなくなる偽物。"""

    def __init__(self, main: Path, net: Network, seconds: float) -> None:
        super().__init__(main)
        self.net, self.seconds = net, seconds

    def ask(self, prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
        got = super().ask(prompt, worktree, step, env)
        self.net.fail(self.seconds)
        return got


def _held(repo: Path) -> lock.Held:
    g = git_adapter.Git(repo)
    taken = lock.take_lock(g, "origin", 7, "a").lock
    assert taken is not None
    return lock.Held(g, "origin", taken)


def _job(repo: Path, held: lock.Held) -> flow.Job:
    return flow.Job(7, repo / ".ndf/run", repo, Fake(repo), {**flow.first_record(7), "step": "check"}, held)


@pytest.fixture
def net(monkeypatch: pytest.MonkeyPatch) -> Network:
    return Network(monkeypatch)


def test_期限より短く届かないだけなら_ndf_run_は戻るまで待って続く(repo: Path, net: Network) -> None:
    held = _held(repo)
    data = _drive(repo, Cut(repo, net, LIFE / 2), held)
    assert data["status"] == flow.DONE
    assert sum(net.waits) >= LIFE / 2 and max(net.waits) <= limits.value(lock.LIMIT, "max_interval")


def test_期限が切れた後に戻っても_ndf_run_は止まらず_取り直されていなければ続く(repo: Path, net: Network) -> None:
    outside = Cut(repo, net, LIFE * 2)
    data = _drive(repo, outside, _held(repo))
    assert data["status"] == flow.DONE and outside.calls.count("ask") == 1
    assert net.clock.elapsed >= LIFE * 2


def _cut_release(net: Network, monkeypatch: pytest.MonkeyPatch, seconds: float) -> None:
    """版上げのロックを取った直後から `seconds` 秒、保存先に届かなくする。"""
    real = lock.take_lock

    def take(*args: Any, **options: Any) -> lock.Got:
        got = real(*args, **options)
        net.fail(seconds)
        return got

    monkeypatch.setattr(lock, "take_lock", take)


def test_期限より短く届かないだけなら_版上げは戻るまで待って出す(
    made: SimpleNamespace, net: Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    _cut_release(net, monkeypatch, LIFE / 2)
    assert run_release.release("patch", made.work)["version"] == "1.2.4"
    assert sum(net.waits) >= LIFE / 2 and made.hub.merges == [9]


def test_期限が切れるまで戻らなければ_版上げはマージせずに止まる(
    made: SimpleNamespace, net: Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    _cut_release(net, monkeypatch, LIFE * 10)
    with pytest.raises(run_release.ReleaseError, match="Could not resolve host"):
        run_release.release("patch", made.work)
    assert net.clock.elapsed >= LIFE and made.hub.merges == []


def _take_over(repo: Path, net: Network, number: int) -> None:
    net.clock.elapsed = LIFE + 1
    assert lock.take_lock(git_adapter.Git(repo), "origin", number, "b").lock is not None


def test_別のマシンが取り直していたら_ndf_run_も版上げも待たずに止まる(repo: Path, net: Network) -> None:
    held = _held(repo)
    _take_over(repo, net, 7)
    with pytest.raises(flow.Failed, match="別のマシンが取り直した"):
        keeping.keep_lock(_job(repo, held))
    with pytest.raises(run_release.ReleaseError, match="別のマシンが取り直した"):
        run_release.extend_lock(held)
    assert net.waits == []


def test_権限の不足なら_ndf_run_も版上げも待たずに止まる(repo: Path, net: Network) -> None:
    held = _held(repo)
    net.fail(LIFE / 2, DENIED)
    with pytest.raises(flow.Failed, match="denied"):
        keeping.keep_lock(_job(repo, held))
    with pytest.raises(run_release.ReleaseError, match="denied"):
        run_release.extend_lock(held)
    assert net.waits == []


def test_待つ間に止める求めがあれば_期限を待たずに止まる(repo: Path, net: Network, monkeypatch: pytest.MonkeyPatch) -> None:
    held = _held(repo)
    net.fail(LIFE / 2)
    monkeypatch.setattr(flow.halt, "requested", lambda *_: True)
    with pytest.raises(halt.Halted):
        keeping.keep_lock(_job(repo, held))
    assert len(net.waits) == 1


def test_工程の中の動きでは待たず_期限の中なら工程を止めずに次の動きで延ばす(repo: Path, net: Network) -> None:
    held = _held(repo)
    job, before = _job(repo, held), held.lock.expires
    net.fail(LIFE / 2)
    with pulse.watch_step(lambda: keeping.record_progress(job)):
        pulse.seen(0)
        net.clock.elapsed = 100
        pulse.seen(1)
        assert (net.waits, held.lock.expires) == ([], before)
        net.clock.elapsed = LIFE / 2
        pulse.seen(2)
    assert held.lock.expires > before
