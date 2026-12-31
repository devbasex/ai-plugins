"""接続の切れ（#7640）: 流れている `ndf run` は止まりにならず、戻るまで待って止まった工程から続く。

時刻は偽の時計で進める（`test_run_lock_outage.Network`）。"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.adapters import claude
from ndf.adapters import git as git_adapter
from ndf.adapters.git import GitError
from ndf.adapters.github import GitHubError
from ndf.adapters.redmine import Kind, RedmineError
from ndf.contracts import limits
from ndf.domains.queue import run_progress
from ndf.domains.run import ai, claims, flow, halt, lock, outage, report
from ndf.domains.run.outside import Answer, Failed

from .conftest import git
from .test_run import Fake
from .test_run_lock_outage import DENIED, LIFE, UNRESOLVED, Network, _held
from .test_run_pulse import _drive

OFFLINE = GitHubError("GitHub へ届かない: GET /x: [Errno -3] Temporary failure in name resolution", unreached=True)
STALL = limits.seconds(run_progress.STALL)


@pytest.fixture
def net(monkeypatch: pytest.MonkeyPatch) -> Network:
    return Network(monkeypatch)


def _wrapped(cause: Exception) -> Exception:
    try:
        raise Failed("包んだ失敗") from cause
    except Failed as exc:
        return exc


@pytest.mark.parametrize(
    ("exc", "place"),
    [
        (OFFLINE, outage.TRACKER),
        (GitError(UNRESOLVED), outage.TRACKER),
        (lock.LockError(f"ロックを読めない: {UNRESOLVED}"), outage.TRACKER),
        (RedmineError(Kind.connect, "redmine が応答を得られなかった（dial tcp: connect: connection refused）"), outage.TRACKER),
        (_wrapped(OFFLINE), outage.TRACKER),
        (GitHubError("Bad credentials", status=401), None),
        (GitHubError("Bad gateway", status=502), None),
        (GitHubError("上限", retry_after=60, quota="rest"), None),
        (GitHubError("届かない: CERTIFICATE_VERIFY_FAILED", unreached=True), None),
        (GitError(DENIED), None),
        (RedmineError(Kind.connect, "redmine を起動できなかった: Exec format error"), None),
        (ValueError(UNRESOLVED), None),
    ],
)
def test_管理先に接続できない失敗だけを見分ける(exc: Exception, place: Optional[str]) -> None:
    assert outage.lost_place(exc) == place


@pytest.mark.parametrize(("unreached", "place"), [(True, outage.AI), (False, None)])
def test_AI_の_API_に接続できない失敗を_ほかの_AI_の失敗と分ける(
    repo: Path, monkeypatch: pytest.MonkeyPatch, unreached: bool, place: Optional[str]
) -> None:
    reply = claude.ClaudeReply.failed("", "claude が誤りで終えた")._replace(unreached=unreached)
    monkeypatch.setattr(ai, "_launch", lambda *_: reply)
    monkeypatch.setattr(ai.account, "pick_account", lambda *_: None)
    with pytest.raises(Failed) as got:
        ai.call_ai("質問", repo, 1, "workflow/run/review.schema.json", ai.Launch(None, "Read"))
    assert got.value.outage == place


def test_登録簿の_API_キーで接続できなくても_別の起動先を試さない(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    reply = claude.ClaudeReply.failed("", "claude が誤りで終えた")._replace(unreached=True)
    monkeypatch.setattr(ai, "_launch", lambda *_: reply)
    monkeypatch.setattr(ai.account, "pick_account", lambda *_: ai.account.Chosen("key:a", {}))
    monkeypatch.setattr(ai.account, "settle_key", lambda *_: True)
    with pytest.raises(Failed) as got:
        ai.call_ai("質問", repo, 1, "workflow/run/review.schema.json", ai.Launch(None, "Read"))
    assert got.value.outage == outage.AI


def test_切れたりつながったりする間は戻ったとみなさず_続けてつながったら戻ったとみなす() -> None:
    need = int(limits.value(outage.LIMIT, "count"))
    tries = [True, False, *[True] * (need - 1), False, *[True] * need]
    left, waits = list(tries), list[float]()
    outage.wait_connected(lambda: left.pop(0), waits.append)
    assert left == []
    assert waits == [limits.value(outage.LIMIT, "interval")] * (len(tries) - 1)  # 確かめるたびに間を空ける


@pytest.mark.parametrize(
    ("place", "env", "remote", "asked"),
    [
        (outage.AI, {}, "https://github.com/o/r.git", ["https://api.anthropic.com"]),
        (outage.AI, {"ANTHROPIC_BASE_URL": "https://gw.example"}, "https://github.com/o/r.git", ["https://gw.example"]),
        (
            outage.AI,
            {"CLAUDE_CODE_USE_BEDROCK": "1", "AWS_REGION": "us-west-2"},
            "https://github.com/o/r.git",
            ["https://bedrock-runtime.us-west-2.amazonaws.com"],
        ),
        (outage.TRACKER, {}, "https://github.com/o/r.git", ["git", outage.GITHUB_API]),
        (outage.TRACKER, {}, "https://git.example/o/r.git", ["git"]),
    ],
)
def test_戻ったかは_接続できない相手だけを_AI_を呼ばずに確かめる(
    repo: Path, monkeypatch: pytest.MonkeyPatch, place: str, env: dict[str, str], remote: str, asked: list[str]
) -> None:
    git(repo, "remote", "set-url", "origin", remote)
    seen = list[str]()
    monkeypatch.setattr(outage.http, "responds", lambda url, seconds: seen.append(url) or True)
    monkeypatch.setattr(outage, "_git_reaches", lambda main, seconds: seen.append("git") or True)
    assert outage.is_connected(place, repo, env)
    assert seen == asked


@pytest.mark.parametrize(("stderr", "reached"), [(UNRESOLVED, False), (DENIED, True)])
def test_git_のリモートは_断られても届いていて_接続できなければ届いていない(
    repo: Path, monkeypatch: pytest.MonkeyPatch, stderr: str, reached: bool
) -> None:
    real = git_adapter.Git.attempt
    cut = git_adapter.Completed(128, "", stderr)
    monkeypatch.setattr(git_adapter.Git, "attempt", lambda self, *args: cut if args[0] == "ls-remote" else real(self, *args))
    assert outage.is_connected(outage.TRACKER, repo, {}) is reached


def test_工程の途中で管理先に接続できなければ_リトライの回数に数えず_戻ったら同じ工程から続く(repo: Path, net: Network) -> None:
    outside = Fake(repo)
    tries = int(limits.value(flow.TRANSIENT, "attempts")) + 2
    outside.merge_errors = [OFFLINE] * tries
    data = _drive(repo, outside)
    assert (data["status"], data["repairs"]) == (flow.DONE, 0)
    assert outside.calls == ["ask", "check", "pr", *["merge"] * (tries + 1), "close"]
    assert [flow.set_aside(t) for t in data["times"] if t["step"] == "merge"] == [True] * tries + [False]  # 失敗の数に入らない


class Offline(Fake):
    """最初の AI の呼び出しが、AI の API に `seconds` 秒接続できずに失敗する偽物。`during` は切れている間、戻ったかを確かめるたびに呼ぶ。"""

    def __init__(self, main: Path, net: Network, seconds: float, during: Callable[[], None] = lambda: None) -> None:
        super().__init__(main)
        self.net, self.left, self.during, self.places = net, seconds, during, list[str]()

    def ask(self, prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
        if self.left:
            back, self.left = self.net.clock.elapsed + self.left, 0

            def connected(place: str, main: Path) -> bool:
                self.places.append(place)
                if self.net.clock.elapsed < back:
                    self.during()
                return self.net.clock.elapsed >= back

            outage.is_connected = connected  # type: ignore[assignment]  # `net` の monkeypatch が元へ戻す
            failed = Failed("Can't reach the API server")
            failed.outage = outage.AI
            raise failed
        return super().ask(prompt, worktree, step, env)


def test_AI_の_API_だけが切れている間は_ロックを延ばしながら待ち_固まった実行にも止まりにも見えない(repo: Path, net: Network) -> None:
    states, lapsed = list[Any](), list[bool]()
    held = _held(repo)

    def look() -> None:
        row = report.progress_rows(repo / ".ndf/run", [7])[0]
        assert row["reason"].startswith(outage.lost_text(outage.AI)) and row["waiting"]["place"] == outage.AI
        states.append(run_progress.stalled_reason(row, net.clock.at(), alive=True))
        states.append(run_progress.read_states([row], [7], lambda _: True)[7][0])
        lapsed.append(held.lapsed())

    outside = Offline(repo, net, max(LIFE, STALL) * 1.1, look)
    data = _drive(repo, outside, held)
    assert (data["status"], data["reason"]) == (flow.DONE, None)
    assert set(states) == {None, flow.RUNNING}  # 計画の `running` に残るので、並びとスロットを保つ
    assert not any(lapsed)
    assert set(outside.places) == {outage.AI}
    assert not list((repo / ".ndf/run" / outage.FOLDER).iterdir())


def test_待つ間に人が止めれば_戻るのを待たずに止まる(repo: Path, net: Network) -> None:
    outside = Offline(repo, net, LIFE, lambda: halt.request(repo / ".ndf/run", 7))
    assert _drive(repo, outside)["status"] == halt.USER_STOP
    assert net.clock.elapsed < LIFE


def test_切れている間に別のマシンが取り直していたら_続けずに譲る(repo: Path, net: Network, monkeypatch: pytest.MonkeyPatch) -> None:
    held, outside = _held(repo), Fake(repo)
    outside.merge_errors = [OFFLINE]

    def back(*_: Any) -> bool:
        if net.clock.elapsed <= LIFE:
            net.clock.elapsed += LIFE + 1
            assert lock.take_lock(git_adapter.Git(repo), "origin", 7, "b").lock is not None
        return True

    monkeypatch.setattr(outage, "is_connected", back)
    data = _drive(repo, outside, held)
    assert data["status"] == flow.STOPPED and "別のマシンが取り直した" in data["reason"]
    assert outside.calls.count("merge") == 1


def _claiming(repo: Path, monkeypatch: pytest.MonkeyPatch, takes: list[Any]) -> tuple[flow.Job, Callable[[], set[int]]]:
    """着手のロックの取得が `takes` の順に失敗するか取れる Issue と、ロックを掛ける手。"""

    def take(*_: Any, **_k: Any) -> lock.Got:
        got = takes.pop(0)
        if isinstance(got, Exception):
            raise got
        return got

    monkeypatch.setattr(lock, "take_lock", take)
    folder = repo / ".ndf/run"
    folder.mkdir(parents=True, exist_ok=True)
    job = flow.Job.open(7, folder, repo, Fake(repo))
    return job, lambda: claims.lock_all([job], repo, job.outside)


CUT = lock.LockError(f"ロックを読めない: {UNRESOLVED}")


def test_着手のロックを取る時に接続できなければ_止まりにせず_戻ったら取る(
    repo: Path, net: Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    mine = lock.Lock(7, "c", "a", "今", "あと")
    job, claim = _claiming(repo, monkeypatch, [CUT, CUT, lock.Got(mine)])
    assert claim() == set()
    assert job.held is not None and job.held.lock == mine and "status" not in job.data


def test_着手のロックを待つ間に別のマシンが取っていたら_譲る(repo: Path, net: Network, monkeypatch: pytest.MonkeyPatch) -> None:
    job, claim = _claiming(repo, monkeypatch, [CUT, lock.Got(None, holder=lock.Lock(7, "c", "b", "今", "あと"))])
    assert claim() == {7}
    assert job.held is None and "他のマシン b が流している" in job.data["reason"]


def test_記録の無い_Issue_が着手のロックを待つ間も_流れていると読め_止める求めに応じる(
    repo: Path, net: Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder, seen = repo / ".ndf/run", list[dict[str, Any]]()

    def cut(*_: Any) -> bool:
        seen.extend(report.progress_rows(folder, [7]))
        halt.request(folder, 7)
        return False

    monkeypatch.setattr(outage, "is_connected", cut)
    job, claim = _claiming(repo, monkeypatch, [CUT])
    assert claim() == {7}
    assert (seen[0]["result"], seen[0]["step"], seen[0]["waiting"]["place"]) == (flow.RUNNING, claims.STEP, outage.TRACKER)
    [row] = report.progress_rows(folder, [7])
    assert (row["result"], row["step"]) == (halt.USER_STOP, claims.STEP)


def test_待つマーカーを書いたプロセスが終わっていれば_待っていると読まない(tmp_path: Path) -> None:
    with outage.noted(tmp_path, 7, outage.TRACKER):
        path = tmp_path / outage.FOLDER / "7.json"
        assert 7 in outage.waiting_marks(tmp_path)
        path.write_text(json.dumps({**json.loads(path.read_text()), "start": 1.0}))
        assert outage.waiting_marks(tmp_path) == {}
