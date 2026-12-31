"""GitHub の上限か一時的な失敗で Issue を読めない間、`ndf run` は承認の止まりにせず、待って同じ所から続ける（#7855）。

待ちは `halt.wait_until` を差し替えて、本物の時間を待たない。"""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from ndf.adapters.github import GitHubError
from ndf.adapters.redmine import Kind, RedmineError
from ndf.contracts import limits
from ndf.core import places
from ndf.domains.run import claims, flow, halt, issue_gate, keeping, outage, report, stops
from ndf.domains.run.issue_history import Authorship
from ndf.domains.run.outside import Behind, TrackerUnread

from . import test_issue_gate
from .conftest import git
from .test_issue_admission import ME, OTHER
from .test_issue_gate import ADDED, BODY, MARKER, NUMBER, World
from .test_run_lock_outage import LIFE, Network, _held, _job

world = test_issue_gate.world  # Issue 7 を、偽の管理先と AI で流す場
LIMITED = GitHubError("GitHub の上限（graphql のスロット）: graphql", retry_after=600, quota="graphql")
BAD_GATEWAY = GitHubError("GitHub が断った（502）: graphql", status=502)
FOREVER = float("inf")


class Quota:
    """Issue の作成者と履歴の読み取りを、`skip` 回だけ通した後に `left` 回 `error` で落とす。`waited` は、落ちてから読み直すまでに待った秒の合計。"""

    def __init__(self, world: World, monkeypatch: pytest.MonkeyPatch) -> None:
        self.left, self.skip, self.error, self.waited = 0.0, 0, LIMITED, 0.0
        self.is_cut = False
        self.on_wait: Callable[[], None] = lambda: None
        real = world.board.authorship

        def authorship(number: int, texts: bool) -> Authorship:
            if self.left > 0 and self.skip <= 0:
                self.left, self.is_cut = self.left - 1, True
                raise self.error
            self.skip, self.is_cut = self.skip - 1, False
            return real(number, texts)

        def wait_until(check: Callable[[], Any], deadline: float) -> bool:
            if self.is_cut:  # マージの順番など、ほかの待ちは数えない
                self.waited += max(0.0, deadline - time.monotonic())
                self.on_wait()
            return bool(check())

        monkeypatch.setattr(world.board, "authorship", authorship)
        monkeypatch.setattr(halt, "wait_until", wait_until)

    def fail(self, times: float, skip: int = 0) -> None:
        self.left, self.skip = times, skip


@pytest.fixture
def quota(world: World, monkeypatch: pytest.MonkeyPatch) -> Quota:
    world.board.write(ME, BODY)
    return Quota(world, monkeypatch)


def _assert_unread(world: World, data: dict[str, Any], step: str) -> None:
    """読めないと分かる理由で `step` に止まり、承認を求めず、マージもしていない。"""
    assert (data["status"], data["step"]) == (flow.STOPPED, step)
    assert "読めない" in data["reason"] and str(LIMITED) in data["reason"]
    assert world.stop()["kind"] == stops.OUTAGE and stops.OF_CONTENT not in world.stop()
    assert (world.questions(), world.outside.hub.sent) == ([], 0)


@pytest.mark.parametrize("error", [LIMITED, BAD_GATEWAY])
@pytest.mark.parametrize("place", ["claim", "ask", "ci"])
def test_上限か一時的な失敗で読めない間は_待って同じ所から続ける(world: World, quota: Quota, place: str, error: GitHubError) -> None:
    quota.error = error
    if place == "claim":
        quota.fail(2)
    else:
        world.outside.hooks[place] = lambda: quota.fail(2)
    data = world.run()
    assert (data["status"], world.asked(), world.outside.hub.sent, world.questions()) == ("done", 1, 1, [])
    each = error.retry_after or limits.value(issue_gate.WAIT, "interval")
    assert quota.left == 0 and quota.waited == pytest.approx(2 * each, abs=1)


@pytest.mark.parametrize("place", ["claim", "merge"])
def test_待っても読めなければ_承認を求めずに止まり_読めるようになれば同じ工程から続く(world: World, quota: Quota, place: str) -> None:
    if place == "claim":
        quota.fail(FOREVER)
    else:
        world.outside.hooks["ci"] = lambda: quota.fail(FOREVER)
    _assert_unread(world, world.run(), place)
    assert quota.waited == pytest.approx(limits.seconds(issue_gate.WAIT), abs=10)
    quota.fail(0)
    assert (world.run()["status"], world.asked()) == ("done", 1)


def _job_at_merge(world: World) -> flow.Job:
    job = flow.Job.open(NUMBER, places.prepare("ndf-run", world.repo), world.repo, world.outside)
    issue_gate.put_gate(job)
    return job


def test_マージの直前に承認の確かめの後で読めなくなっても_本文を読まないまま進まない(world: World, quota: Quota) -> None:
    job = _job_at_merge(world)
    quota.fail(FOREVER, skip=1)  # 承認の確かめは通り、続く本文の読み直しから落ちる
    with pytest.raises(TrackerUnread):
        claims.recheck_body(job, world.outside)


def test_本文の読み直しを待つ間に止める求めがあれば_進まずに止まる(world: World, quota: Quota) -> None:
    job = _job_at_merge(world)
    quota.fail(FOREVER, skip=1)
    quota.on_wait = lambda: halt.request(job.folder, NUMBER, "人が止めた")
    with pytest.raises(halt.Halted):
        claims.recheck_body(job, world.outside)


def test_待つ間に内容が変わっていれば_今までどおり承認を求めて止まる(world: World, quota: Quota) -> None:
    def cut() -> None:
        world.board.write(OTHER, ADDED)
        quota.fail(2)

    world.outside.hooks["ci"] = cut
    world.assert_stopped(world.run(), "merge")
    assert (world.stop()[stops.OF_CONTENT], len(world.questions())) == (True, 1)
    world.approve()
    assert world.run()["status"] == "done" and MARKER in world.outside.prompts[-1]


def test_待つ間に止める求めがあれば_マージせずに止まる(world: World, quota: Quota) -> None:
    folder = places.prepare("ndf-run", world.repo)
    world.outside.hooks["ci"] = lambda: quota.fail(FOREVER)
    quota.on_wait = lambda: halt.request(folder, NUMBER, "人が止めた")
    data = world.run()
    assert (data["status"], data["step"], world.outside.hub.sent) == (halt.USER_STOP, "merge", 0)


def test_衝突を解いた直後に読めずに止まっても_解いた作業から続く(world: World, quota: Quota, tmp_path: Path) -> None:
    origin, other, real, tries = tmp_path / "origin.git", tmp_path / "other", world.outside.merge, list[str]()
    pushed = list[str]()

    def merge(*args: Any, **rest: Any) -> Any:
        tries.append("merge")
        if len(tries) > 1:
            pushed.append(git(origin, "show", "run/7:a.txt"))
            git(origin, "merge-base", "--is-ancestor", "main", "run/7")  # 解いたマージ先も入っている
            return real(*args, **rest)
        git(tmp_path, "clone", str(origin), str(other))
        (other / "a.txt").write_text("other\n")
        git(other, "add", "-A")
        git(other, "commit", "-m", "別の変更")
        git(other, "push")
        world.outside.hooks["ask"] = lambda: quota.fail(FOREVER)  # 次に呼ぶ AI が衝突を解いた直後から読めない
        raise Behind("遅れている")

    world.outside.merge = merge  # type: ignore[method-assign]
    stopped = world.run()
    _assert_unread(world, stopped, stopped["step"])
    assert (stopped["conflicts"], world.asked()) == (1, 2)
    solved = (Path(stopped["worktree"]) / "a.txt").read_text()
    quota.fail(0)
    done = world.run()
    assert (done["status"], done["conflicts"], world.asked()) == ("done", 1, 2)  # 衝突を解く AI をもう一度呼ばない
    assert pushed == [solved]


def test_待つ間もロックを延ばし_待っていることを進み具合に出す(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    net, held, shown = Network(monkeypatch), _held(repo), list[dict[str, Any]]()
    job = _job(repo, held)
    job.folder.mkdir(parents=True, exist_ok=True)
    sleep = net.sleep

    def watched(seconds: float) -> None:
        sleep(seconds)
        shown.extend(report.issue_records(job.folder, [7]))

    monkeypatch.setattr(net, "sleep", watched)
    keeping.rest_unreadable(job, LIFE * 2)
    assert net.clock.elapsed == pytest.approx(LIFE * 2, abs=1) and not held.lapsed()
    assert {(r["status"], r["waiting"]["kind"], r["waiting"]["place"]) for r in shown} == {(flow.RUNNING, outage.KIND, outage.UNREADABLE)}
    assert outage.waiting_marks(job.folder) == {}


@pytest.mark.parametrize(
    ("exc", "waits"),
    [
        (LIMITED, True),
        (GitHubError("上限", status=403, quota="rest"), True),
        (BAD_GATEWAY, True),
        (RedmineError(Kind.server, "redmine が 503 を返した", status=503), True),
        (RedmineError(Kind.timeout, "redmine が終わらない"), True),
        (RedmineError(Kind.http, "redmine が 429 を返した", status=429), True),
        (GitHubError("Bad credentials", status=401), False),
        (GitHubError("権限が無い"), False),
        (GitHubError("届かない: CERTIFICATE_VERIFY_FAILED", unreached=True), False),
        (RedmineError(Kind.auth, "キーが違う", status=401), False),
        (OSError("読めない"), False),
    ],
)
def test_待てば直る失敗だけを待つ(exc: Exception, waits: bool) -> None:
    assert outage.is_unreadable_for_now(exc) is waits


def test_待っても読めない失敗は_工程のリトライにも接続の待ちにも回さない() -> None:
    failed = TrackerUnread("読めない", note=stops.outage_note(outage.TRACKER))
    failed.__cause__ = LIMITED
    assert (flow.lost_by(failed), failed.transient) == (None, False)
