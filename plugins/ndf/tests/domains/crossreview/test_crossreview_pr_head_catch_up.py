"""push の直後に読んだ PR の head が古いとき、GitHub の反映を待って読み直す（#4754）。

GitHub の応答（スレッドの一覧と head）・待ち・時計を差し替え、実際には待たない。git は一時の origin で本物を打つ。
"""

from __future__ import annotations

import functools
import time
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import httpx
import pytest
from githubkit import GitHub as Client
from githubkit.exception import RateLimitExceeded, SecondaryRateLimitExceeded
from githubkit.response import Response

from ndf.adapters import git, github, github_limits
from ndf.contracts import limits
from ndf.domains.crossreview import carry, drive, report_decide, reviewed_pr, store, threads
from ndf.domains.crossreview import finish_decide as fin

from ._repos import BRANCH, sh
from .conftest import FakePort
from .test_crossreview_run import PR, Fake, _run

REPO = "octo/repo"
QUIET: dict[str, list[Any]] = {"codex": [[]], "kiro": [[]]}


class Clock:
    """差し替える時計と待ち。実際の `time.monotonic` から始める（git の締め切りと同じ時計で数えるため）。"""

    def __init__(self) -> None:
        self.start = self.now = time.monotonic()
        self.waits: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.waits.append(seconds)
        self.now += seconds

    @property
    def elapsed(self) -> float:
        return self.now - self.start


class Scripted(FakePort):
    """スレッドの一覧を読むたびに、`heads` の次の head を持つ PR を返す偽物（尽きたら最後の head）。`takes` は 1 回の
    読み込みで進む秒。`seeded` が真なら、`conftest` が状態に対象のリポジトリを書く（読んだ PR の確認が不要な状態）。"""

    def __init__(self, clock: Clock, *heads: str, branch: str = BRANCH, takes: float = 0, seeded: bool = False):
        super().__init__()
        self.clock, self.heads, self.branch, self.takes = clock, heads, branch, takes
        self.listed = 0
        self.head = ""
        self.repo_name = "o/r" if seeded else REPO
        if not seeded:
            self.read_pr = self._read_pr

    def open_threads(self, window: Any = None) -> list:
        self.head = self.heads[min(self.listed, len(self.heads) - 1)]
        self.listed += 1
        self.clock.now += self.takes
        return []

    def _read_pr(self) -> Optional[threads.ReadPr]:
        return threads.ReadPr(f"{self.repo_name}#{PR}", self.branch, self.head, self.repo_name) if self.head else None

    def read_pr(self) -> Optional[threads.ReadPr]:
        return self._read_pr()


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    fake = Clock()
    monkeypatch.setattr(drive, "drive", functools.partial(drive.drive, timer=reviewed_pr.Timer(fake.sleep, fake)))
    return fake


def _tip(wt: Path) -> str:
    return sh(wt, "rev-parse", "HEAD").strip()


def _old(wt: Path) -> str:
    """手元の先頭の 1 つ前のコミット（GitHub がまだ反映していない head）。"""
    return sh(wt, "rev-parse", "HEAD~1").strip()


def _checked_run(capsys, monkeypatch, wt: Path, tmp_path: Path) -> tuple[Fake, dict, Path]:
    """読んだ PR の確認が必要な起動（`--reviewed-pr-out`）。"""
    fake = Fake(tmp_path / "st", dict(QUIET))
    pr_out = tmp_path / "reviewed-pr"
    _, got = _run(capsys, monkeypatch, fake, wt, "--reviewed-out", str(tmp_path / "head"), "--reviewed-pr-out", str(pr_out))
    return fake, got, pr_out


def test_a_stale_head_is_read_again_until_it_matches(wt: Path, tmp_path: Path, capsys, monkeypatch, hub, clock: Clock) -> None:
    """受け入れ条件 1: 1 回目は祖先の古い head、2 回目は手元の先頭なら、1 回待って相手役を起動し、読み直した PR を記録する。"""
    hub.port = port = Scripted(clock, _old(wt), _tip(wt))
    fake, got, pr_out = _checked_run(capsys, monkeypatch, wt, tmp_path)
    assert (got["status"], sorted(fake.calls)) == ("ok", ["codex", "kiro"])
    assert (port.listed, len(clock.waits), port.reads) == (2, 1, 1)
    assert pr_out.read_text(encoding="utf-8") == f"{REPO}#{PR}\n"


def test_a_head_that_stays_stale_stops_at_the_limit(wt: Path, tmp_path: Path, capsys, monkeypatch, hub, clock: Clock) -> None:
    """受け入れ条件 2: 祖先の head のままなら、7 回読んで 6 回待ち、今と同じ理由の文と上限まで待った注意で止まる。"""
    old = _old(wt)
    hub.port = port = Scripted(clock, old)
    monkeypatch.setattr(port, "author_access", lambda: pytest.fail("止まる起動で作者の権限を読んだ"))
    fake, got, _ = _checked_run(capsys, monkeypatch, wt, tmp_path)
    assert (got["cause"]["kind"], fake.calls) == ("precondition", [])
    assert (port.listed, clock.waits) == (7, [10] * 6)
    assert f"の head（{BRANCH} の {old[:9]}）が、レビューするブランチ {BRANCH} の取得した先頭 {_tip(wt)[:9]} と違う" in got["summary"]
    assert "6 回読み直しても" in got["summary"]


def test_slow_reads_stop_before_two_minutes(wt: Path, tmp_path: Path, capsys, monkeypatch, hub, clock: Clock) -> None:
    """受け入れ条件 3: 読み込みが時間を使っても、最初の読み込みから 120 秒を超える前に読み直しを終える。"""
    hub.port = port = Scripted(clock, _old(wt), takes=22)
    fake, got, _ = _checked_run(capsys, monkeypatch, wt, tmp_path)
    assert (got["cause"]["kind"], fake.calls) == ("precondition", [])
    assert 1 < port.listed < 7 and clock.elapsed <= 120
    assert "期限（120 秒）に収まらない" in got["summary"]


@pytest.mark.parametrize("case", ["unknown-commit", "diverged-commit", "other-branch"])
def test_a_head_that_is_not_an_ancestor_stops_without_waiting(
    wt: Path, tmp_path: Path, capsys, monkeypatch, hub, clock: Clock, case: str
) -> None:
    """受け入れ条件 4: 手元に無いコミット・分かれたコミット・別の head ブランチは、読み直さずに今と同じく止まる。"""
    if case == "diverged-commit":
        tree = sh(wt, "rev-parse", "HEAD~1^{tree}").strip()
        head = sh(wt, "commit-tree", tree, "-p", "HEAD~1", "-m", "別の変更").strip()
    else:
        head = "0" * 40 if case == "unknown-commit" else _old(wt)
    hub.port = port = Scripted(clock, head, branch="other/branch" if case == "other-branch" else BRANCH)
    fake, got, _ = _checked_run(capsys, monkeypatch, wt, tmp_path)
    assert (got["cause"]["kind"], fake.calls) == ("precondition", [])
    assert (port.listed, clock.waits) == (1, [])
    assert "と違う" in got["summary"] and "読み直しても" not in got["summary"]


def test_a_matching_head_starts_without_waiting(wt: Path, tmp_path: Path, capsys, monkeypatch, hub, clock: Clock) -> None:
    """受け入れ条件 5: 1 回目に一致すれば、読み直さず、待たずに相手役を起動する。"""
    hub.port = port = Scripted(clock, _tip(wt))
    fake, got, _ = _checked_run(capsys, monkeypatch, wt, tmp_path)
    assert (got["status"], sorted(fake.calls)) == ("ok", ["codex", "kiro"])
    assert (port.listed, clock.waits) == (1, [])


def test_a_run_that_needs_no_check_does_not_wait(wt: Path, tmp_path: Path, capsys, monkeypatch, hub, clock: Clock) -> None:
    """働く範囲: 読んだ PR の確認が不要な起動は、祖先の古い head を読んでも待たずに進む。"""
    hub.port = port = Scripted(clock, _old(wt), seeded=True)
    fake = Fake(tmp_path / "st", dict(QUIET))
    _, got = _run(capsys, monkeypatch, fake, wt)
    assert (got["status"], sorted(fake.calls), clock.waits) == ("ok", ["codex", "kiro"], [])
    assert port.listed == 1


def test_saved_rounds_without_a_target_stop_before_reading_again(wt: Path, tmp_path: Path, capsys, monkeypatch, hub, clock: Clock) -> None:
    """働く範囲: 対象のリポジトリの記録が無く保存済みのラウンドがある状態は、読み直さずにその理由で止まる。"""
    hub.port = Scripted(clock, _old(wt))
    state_dir = tmp_path / "st"
    state_dir.mkdir()
    store.write_object(store.state_pr(state_dir, PR).path, {store.ROUNDS: [{"round": 1, "verdict": fin.CONVERGED, "head": _old(wt)}]})
    fake = Fake(state_dir, dict(QUIET))
    _, got = _run(capsys, monkeypatch, fake, wt)
    assert (got["cause"]["kind"], fake.calls, clock.waits) == ("precondition", [], [])
    assert store.target_unknown(state_dir) in got["summary"]


def test_the_policy_keeps_the_waits_within_two_minutes() -> None:
    """受け入れ条件 3: 待ちの合計も、実経過の上限も 120 秒以下である。"""
    attempts, interval = limits.value(reviewed_pr.CATCH_UP, "attempts"), limits.value(reviewed_pr.CATCH_UP, "interval")
    assert attempts * interval <= 120 and limits.value(reviewed_pr.CATCH_UP, "budget") <= 120


def test_the_time_before_the_sync_counts_against_the_limit(wt: Path, tmp_path: Path, capsys, monkeypatch, hub, clock: Clock) -> None:
    """受け入れ条件 3: `--follow-base` の起動は同期の前に PR を読むので、その時間も含めて 120 秒を超える前に読み直しを終える。"""

    class SlowBase(Scripted):
        def base(self, window: Any = None) -> str:
            assert window is not None
            self.clock.now += 50
            return "main"

    hub.port = SlowBase(clock, _old(wt))
    monkeypatch.setattr(reviewed_pr, "fetch_repo", lambda g, remote: REPO)
    fake = Fake(tmp_path / "st", dict(QUIET))
    _, got = _run(capsys, monkeypatch, fake, wt, "--follow-base")
    assert (got["cause"]["kind"], fake.calls) == ("precondition", [])
    assert clock.elapsed <= 120 and clock.waits == [10] * 6


def test_a_read_before_the_sync_that_runs_out_of_time_stops_before_the_sync(
    wt: Path, tmp_path: Path, capsys, monkeypatch, hub, clock: Clock
) -> None:
    """同期の前の読み込みが期限を過ぎたら、同期せずに、マージ先を読めない理由で止まる。"""
    hub.port = Scripted(clock, _tip(wt))

    def expired(until: float, clock_: Any, call: Any) -> Any:
        raise threads.Expired

    monkeypatch.setattr(threads, "bounded", expired)
    monkeypatch.setattr(reviewed_pr.worktree, "sync_worktree", lambda *a, **k: pytest.fail("同期した"))
    fake = Fake(tmp_path / "st", dict(QUIET))
    _, got = _run(capsys, monkeypatch, fake, wt, "--follow-base")
    assert (got["cause"]["kind"], fake.calls) == ("precondition", [])
    assert "マージ先のブランチを読めない" in got["summary"] and "期限（120 秒）を過ぎた" in got["summary"]


# --- 読み直しの繰り返し（`reviewed_pr.catch_up`） ------------------------------------------------


TIP, OLD, ELSEWHERE = "tip", "old", "elsewhere"


def _pr(head: str) -> threads.ReadPr:
    return threads.ReadPr("o/r#9", BRANCH, head, "o/r")


def _catch_up(monkeypatch: pytest.MonkeyPatch, clock: Clock, *rounds: Any, check: bool = True) -> tuple[Any, SimpleNamespace, list]:
    """`rounds` を順に読み込みの結果にする（head の文字列か、送出する例外。尽きたら最後を繰り返す）。祖先は `OLD` だけ。"""
    monkeypatch.setattr(reviewed_pr, "behind", lambda run, pr, until=None: pr is not None and pr.head == OLD)
    run = SimpleNamespace(
        cfg=SimpleNamespace(check_pr=check, branch=BRANCH),
        data={store.REPO_KEY: "o/r"},
        synced_head=TIP,
        sent=TIP,
        warnings=[],
        catch_up_until=None,
    )
    reads: list[Any] = []

    def read(warnings: list[str], window: Any) -> carry.Prior:
        got = rounds[min(len(reads), len(rounds) - 1)]
        reads.append(window)
        if isinstance(got, Exception):
            raise got
        return carry.Prior(pr=_pr(got))

    def inline(until: float, clock_: Any, call: Any) -> Any:
        return call()

    return lambda: reviewed_pr.catch_up(run, read, clock.sleep, clock, inline), run, reads


def test_a_run_without_the_check_reads_once_without_a_window(monkeypatch: pytest.MonkeyPatch) -> None:
    go, _, reads = _catch_up(monkeypatch, Clock(), OLD, check=False)
    assert go().pr == _pr(OLD) and reads == [None]


@pytest.mark.parametrize("last", [TIP, OLD])
def test_a_head_that_moved_to_a_readable_one_is_read_again(monkeypatch: pytest.MonkeyPatch, last: str) -> None:
    """読み込みの途中で head が手元の先頭かその祖先へ変わった回は、一覧を捨てて読み直す。"""
    clock = Clock()
    go, _, reads = _catch_up(monkeypatch, clock, threads.HeadMoved(_pr(OLD), _pr(last)), TIP)
    assert go().pr == _pr(TIP) and (len(reads), clock.waits) == (2, [10])


def test_a_head_that_moved_elsewhere_is_not_read_again(monkeypatch: pytest.MonkeyPatch) -> None:
    """受け入れ条件 4: 祖先でない head へ変わった回は、待たずに `HeadMoved` を出す。"""
    clock = Clock()
    go, _, reads = _catch_up(monkeypatch, clock, threads.HeadMoved(_pr(OLD), _pr(ELSEWHERE)))
    with pytest.raises(threads.HeadMoved):
        go()
    assert (len(reads), clock.waits) == (1, [])


def test_a_head_that_keeps_moving_never_returns_a_pull_request(monkeypatch: pytest.MonkeyPatch) -> None:
    """最後の読み直しまで head が変わり続けたら、最初のページが一致していても PR を返さない。"""
    clock = Clock()
    go, run, reads = _catch_up(monkeypatch, clock, threads.HeadMoved(_pr(TIP), _pr(OLD)))
    with pytest.raises(threads.HeadMoved):
        go()
    assert (len(reads), len(clock.waits), run.warnings) == (7, 6, [])


def test_a_read_past_the_deadline_returns_no_pull_request(monkeypatch: pytest.MonkeyPatch) -> None:
    go, run, reads = _catch_up(monkeypatch, Clock(), OLD, threads.Expired())
    assert go().pr is None and len(reads) == 2
    assert run.warnings == [reviewed_pr.EXPIRED.format(budget=120)]


def test_a_later_read_that_fails_returns_no_pull_request(monkeypatch: pytest.MonkeyPatch) -> None:
    """2 回目からの回で一覧を最後まで読めなければ、一致する head でも PR を返さない（欠けた一覧で引き継ぎを落とさない）。"""
    clock = Clock()
    _, run, _ = _catch_up(monkeypatch, clock, OLD)
    read_count: list[int] = []

    def read(warnings: list[str], window: Any) -> carry.Prior:
        read_count.append(1)
        if len(read_count) > 1:
            warnings.append("読めない")
        return carry.Prior(pr=_pr(TIP if len(read_count) > 1 else OLD))

    got = reviewed_pr.catch_up(run, read, clock.sleep, clock, lambda until, c, call: call())
    assert (got.pr, len(read_count), run.warnings) == (None, 2, ["読めない"])


def test_the_same_stale_head_is_checked_against_git_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """上限まで同じ古い head が返っても、祖先の判定は 1 回だけ打つ。"""
    clock = Clock()
    go, _, reads = _catch_up(monkeypatch, clock, OLD)
    checked: list[str] = []
    monkeypatch.setattr(reviewed_pr, "behind", lambda run, pr, until=None: checked.append(pr.head) or pr.head == OLD)
    go()
    assert (len(reads), checked) == (7, [OLD])


@pytest.mark.parametrize(("before_sync", "want"), [(False, True), (True, False)], ids=["first-read", "re-read-after-discard"])
def test_a_first_read_with_a_missing_page_is_used_only_when_it_is_the_first_read(
    monkeypatch: pytest.MonkeyPatch, before_sync: bool, want: bool
) -> None:
    """一覧の続きを読めなかった 1 回目は、起動で初めて読む回なら一致した PR を使い（#3780）、同期の前の一覧を捨てて取り直す回なら使わない。"""
    clock = Clock()
    _, run, _ = _catch_up(monkeypatch, clock, TIP)
    run.catch_up_until = clock.now + 60 if before_sync else None

    def read(warnings: list[str], window: Any) -> carry.Prior:
        warnings.append("読めない")
        return carry.Prior(pr=_pr(TIP))

    got = reviewed_pr.catch_up(run, read, clock.sleep, clock, lambda until, c, call: call())
    assert (got.pr == _pr(TIP), run.warnings, clock.waits) == (want, ["読めない"], [])


@pytest.mark.parametrize("left", [-1, 0.001, 60], ids=["past", "just-before", "ahead"])
def test_a_list_read_before_the_sync_is_used_whatever_the_time(monkeypatch: pytest.MonkeyPatch, left: float) -> None:
    """同期の前に読んだ一致する一覧は、時刻によらず `bounded` を通さずに受け取り、待ちも読み直しもしない。"""
    clock = Clock()
    _, run, _ = _catch_up(monkeypatch, clock, TIP)
    run.catch_up_until = clock.now + left

    def read(warnings: list[str], window: Any) -> carry.Prior:
        return carry.Prior(pr=_pr(TIP))

    got = reviewed_pr.catch_up(run, read, clock.sleep, clock, lambda *a: pytest.fail("bounded を通した"), prefetched=True)
    assert (got.pr, run.warnings, clock.waits) == (_pr(TIP), [], [])


@pytest.mark.parametrize(
    ("head", "branch", "want"),
    [("old", BRANCH, True), ("tip", BRANCH, False), ("missing", BRANCH, False), ("old", "other/branch", False)],
)
def test_behind_is_only_an_ancestor_of_the_same_branch(wt: Path, head: str, branch: str, want: bool) -> None:
    sha = {"old": _old(wt), "tip": _tip(wt), "missing": "0" * 40}[head]
    run = SimpleNamespace(cfg=SimpleNamespace(branch=BRANCH), g=git.Git(wt), synced_head=_tip(wt), sent=_tip(wt))
    assert reviewed_pr.behind(run, threads.ReadPr("o/r#9", branch, sha, "o/r"), time.monotonic() + 60) is want


def test_behind_does_not_fetch_a_missing_head(wt: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """部分クローンでも、手元に無い head をリモートから取得しない（`git.Git.offline` の環境で確かめる）。"""
    used: list[Any] = []
    real = git._start

    def spy(args: Any, cwd: Any, **kw: Any) -> Any:
        used.append(kw.get("env"))
        return real(args, cwd, **kw)

    monkeypatch.setattr(git, "_start", spy)
    run = SimpleNamespace(cfg=SimpleNamespace(branch=BRANCH), g=git.Git(wt), synced_head=_tip(wt), sent=_tip(wt))
    assert reviewed_pr.behind(run, threads.ReadPr("o/r#9", BRANCH, "0" * 40, "o/r"), time.monotonic() + 60) is False
    assert used and all(env == git.NO_LAZY_FETCH for env in used)


# --- スレッドの一覧の期限と打ち切り（`threads`） -------------------------------------------------


class Pages:
    """ページごとに `heads` の head を返す、スレッドの一覧の偽の GitHub。"""

    repo = "o/r"

    def __init__(self, *heads: str):
        self.heads = heads
        self.requests: list[tuple[Any, Optional[float]]] = []

    def within(self, remaining: Any) -> "Pages":
        return self

    def repository(self, query: str, variables: dict, timeout: Optional[float] = None) -> dict:
        at = int(variables["after"] or 0)
        self.requests.append((variables["after"], timeout))
        page = {"pageInfo": {"hasNextPage": at + 1 < len(self.heads), "endCursor": str(at + 1)}, "nodes": []}
        pull = {"baseRefName": "main", "headRefName": BRANCH, "headRefOid": self.heads[at], "reviewThreads": page}
        return {"pullRequest": {**pull, "headRepository": {"nameWithOwner": "o/r"}}}


def _port(hub: Pages) -> threads.GitHubPort:
    return threads.GitHubPort(hub, None, 9, RuntimeError)


def _window(keep: bool = True, left: float = 100) -> threads.Window:
    return threads.Window(left, lambda: 0.0, lambda pr: keep)


def test_a_stale_first_page_ends_the_read() -> None:
    """決定 3: 古い head の回は、一覧が複数ページでも最初のページの要求だけで終える。要求の時間の上限は残りの秒。"""
    hub = Pages(OLD, OLD)
    _port(hub).open_threads(_window(keep=False))
    assert hub.requests == [(None, 100)]


def test_a_stale_first_page_does_not_check_its_threads() -> None:
    """決定 3: 古い head の回は、最初のページのスレッドの書き手も確かめない（`viewer` の要求を送らない）。"""

    class Marked(Pages):
        def repository(self, query: str, variables: dict, timeout: Optional[float] = None) -> dict:
            got = super().repository(query, variables, timeout)
            first = {"databaseId": 1, "body": report_decide.MARKER, "author": {"login": "me"}}
            node = {"id": "T", "isResolved": False, "path": None, "line": None, "comments": {"nodes": [first]}}
            got["pullRequest"]["reviewThreads"]["nodes"] = [node]
            return got

        def viewer(self) -> Any:
            pytest.fail("捨てるページの書き手を確かめた")

    assert _port(Marked(OLD)).open_threads(_window(keep=False)) == []


class Failing(Pages):
    """`fails` 番目（0 から）のページで読めない偽の GitHub。"""

    def __init__(self, *heads: str, fails: int):
        super().__init__(*heads)
        self.fails = fails

    def repository(self, query: str, variables: dict, timeout: Optional[float] = None) -> dict:
        if int(variables["after"] or 0) == self.fails:
            raise ValueError("読めない")
        return super().repository(query, variables, timeout)


def test_a_head_on_the_first_page_is_kept_when_a_later_page_fails() -> None:
    warnings: list[str] = []
    prior = carry.read_threads(_port(Failing(TIP, TIP, fails=1)), warnings, _window())
    assert prior.pr is not None and prior.pr.head == TIP and len(warnings) == 1


def test_a_read_that_fails_on_the_first_page_does_not_keep_the_previous_head() -> None:
    hub = Failing(OLD, fails=99)
    port = _port(hub)
    port.open_threads(_window())
    hub.fails = 0
    warnings: list[str] = []
    assert carry.read_threads(port, warnings, _window()).pr is None and len(warnings) == 1


def test_without_a_window_every_page_is_read_even_if_the_head_moves() -> None:
    hub = Pages(OLD, TIP)
    _port(hub).open_threads()
    assert len(hub.requests) == 2


def test_a_head_that_moves_between_pages_is_reported() -> None:
    with pytest.raises(threads.HeadMoved) as moved:
        carry.read_threads(_port(Pages(OLD, TIP)), [], _window())
    assert (moved.value.first.head, moved.value.last.head) == (OLD, TIP)


def test_threads_on_several_pages_with_the_same_head_are_all_read() -> None:
    """スレッドのあるページが続き head が動かなければ、マージ先を読む（`base`）ときも head が動いたと誤らず、
    すべてのページのスレッドを読む。"""

    class Threaded(Pages):
        def repository(self, query: str, variables: dict, timeout: Optional[float] = None) -> dict:
            got = super().repository(query, variables, timeout)
            at = int(variables["after"] or 0)
            first = {"databaseId": at + 1, "body": "指摘", "author": {"login": "someone"}}
            node = {"id": f"T{at}", "isResolved": False, "path": None, "line": None, "comments": {"nodes": [first]}}
            got["pullRequest"]["reviewThreads"]["nodes"] = [node]
            return got

    port = _port(Threaded(TIP, TIP))
    assert port.base(_window()) == "main"
    read = port.read_pr()
    assert read is not None and read.head == TIP and len(port.open_threads(_window())) == 2


def test_no_request_is_sent_after_the_deadline() -> None:
    hub, warnings = Pages(TIP), []
    with pytest.raises(threads.Expired):
        carry.read_threads(_port(hub), warnings, _window(left=0))
    assert (hub.requests, warnings) == ([], [])


def test_the_list_read_before_the_sync_is_reported_until_it_is_taken() -> None:
    port = _port(Pages(TIP))
    assert not port.prefetched()
    port.base(_window())
    assert port.prefetched()
    port.open_threads(_window())
    assert not port.prefetched()


@pytest.mark.parametrize(("heads", "requests"), [((TIP, TIP), 2), ((OLD, TIP), 4)])
def test_the_list_read_before_the_sync_is_kept_only_when_the_head_stayed(heads: tuple[str, str], requests: int) -> None:
    """決定 5: 同期の前の読み込みでページの間に head が変わると、マージ先の名前だけを使い、一覧も PR も残さない。"""
    hub = Pages(*heads)
    port = _port(hub)
    assert port.base(_window()) == "main"
    assert (port.read_pr() is None) == (heads[0] != heads[1])
    port.open_threads()
    assert len(hub.requests) == requests


def test_a_secondary_rate_limit_wait_past_the_deadline_is_not_taken() -> None:
    calls: list[int] = []

    class Limited(Exception):
        secondary, hinted, retry_after = True, True, 30.0

    def call() -> None:
        calls.append(1)
        raise Limited

    with pytest.raises(threads.Expired):
        threads.patient(call, Limited, lambda s: pytest.fail("待った"), until=29, clock=lambda: 0.0)
    assert len(calls) == 1


def test_bounded_does_not_call_after_the_deadline() -> None:
    with pytest.raises(threads.Expired):
        threads.bounded(0, lambda: 0.0, lambda: pytest.fail("呼んだ"))


def test_bounded_drops_a_result_that_came_after_the_deadline() -> None:
    now = [0.0]

    def call() -> str:
        now[0] = 121.0
        return "一致"

    with pytest.raises(threads.Expired):
        threads.bounded(120, lambda: now[0], call)


# --- 期限の内でだけ送る GitHub の口（`GitHub.within`） ------------------------------------------


def _hub(sent: list[httpx.Request], status: int = 200) -> github.GitHub:
    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(status, json={"data": {"viewer": {"login": "me", "databaseId": 1}, "repository": {}}})

    return github.GitHub("o/r", Client("t", transport=httpx.MockTransport(handler), http_cache=False))


@pytest.mark.parametrize("call", [lambda h: h.repository("query{x}"), lambda h: h.viewer()], ids=["page", "viewer"])
def test_nothing_is_sent_when_no_time_is_left(call: Any) -> None:
    sent: list[httpx.Request] = []
    with pytest.raises(github_limits.Expired):
        call(_hub(sent).within(lambda: 0.0))
    assert sent == []


@pytest.mark.parametrize("first", ["original", "within"])
def test_the_viewer_is_read_once_for_both(first: str) -> None:
    sent: list[httpx.Request] = []
    original = _hub(sent)
    limited = original.within(lambda: 60.0)
    pair = (original, limited) if first == "original" else (limited, original)
    assert [h.viewer().login for h in pair] == ["me", "me"] and len(sent) == 1


def test_a_secondary_rate_limit_is_not_resent_by_the_client() -> None:
    """二次レート制限の再試行は `threads.patient` だけが持つ（githubkit は送り直さない）。"""
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(429, headers={"retry-after": "1"}, json={"message": "secondary rate limit"})

    hub = github.GitHub("o/r", Client("t", transport=httpx.MockTransport(handler), http_cache=False))
    with pytest.raises(github.GitHubError):
        hub.within(lambda: 60.0).repository("query{x}")
    assert len(sent) == 1


@pytest.mark.parametrize(("kind", "resent"), [(SecondaryRateLimitExceeded, False), (RateLimitExceeded, True)], ids=["secondary", "primary"])
def test_only_a_primary_rate_limit_is_resent_within_the_time_left(kind: type, resent: bool) -> None:
    """期限の内でだけ送る口は、二次レート制限を `threads.patient` に任せ、一次は解除までの待ちが残りに収まれば再送する。"""
    request = httpx.Request("POST", "https://api.github.com/graphql")
    response = Response(httpx.Response(403, json={"message": "limit"}, headers={"retry-after": "1"}, request=request), object)
    decide = github_limits.RetryWithin(lambda: 60.0, every=True)
    assert decide(kind(response, timedelta(seconds=1)), 0).do_retry is resent


def test_a_server_error_is_not_resent_when_the_wait_does_not_fit() -> None:
    sent: list[httpx.Request] = []
    with pytest.raises(github.GitHubError):
        _hub(sent, status=502).within(lambda: 0.5).repository("query{x}")
    assert len(sent) == 1
