"""push の直後に読んだ PR の head が古いとき、GitHub の反映を待って読み直す（#4754）。

GitHub の応答（スレッドの一覧と head）・待ち・時計を差し替え、実際には待たない。git は一時の origin で本物を打つ。
"""

from __future__ import annotations

import functools
import time
from pathlib import Path
from typing import Any, Optional

import pytest

from ndf.domains.crossreview import drive, store, threads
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
    読み込みで進む秒。`seeded` が真なら、`conftest` が状態に対象のリポジトリを書く（読んだ PR の確認が要らない状態）。"""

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
    monkeypatch.setattr(drive, "drive", functools.partial(drive.drive, sleep=fake.sleep, clock=fake))
    return fake


def _tip(wt: Path) -> str:
    return sh(wt, "rev-parse", "HEAD").strip()


def _old(wt: Path) -> str:
    """手元の先頭の 1 つ前のコミット（GitHub がまだ反映していない head）。"""
    return sh(wt, "rev-parse", "HEAD~1").strip()


def _checked_run(capsys, monkeypatch, wt: Path, tmp_path: Path) -> tuple[Fake, dict, Path]:
    """読んだ PR の確認が要る起動（`--reviewed-pr-out`）。"""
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
    fake, got, _ = _checked_run(capsys, monkeypatch, wt, tmp_path)
    assert (got["cause"]["kind"], fake.calls) == ("precondition", [])
    assert (port.listed, clock.waits) == (7, [10] * 6)
    assert f"の head（{BRANCH} の {old[:9]}）が、レビューするブランチ {BRANCH} の取得した先頭 {_tip(wt)[:9]} と違う" in got["summary"]
    assert "6 回読み直しても" in got["summary"]


def test_slow_reads_stop_before_two_minutes(wt: Path, tmp_path: Path, capsys, monkeypatch, hub, clock: Clock) -> None:
    """受け入れ条件 3: 読み込みが時間を使っても、最初の読み込みから 120 秒を超える前に読み直しを終える。"""
    hub.port = port = Scripted(clock, _old(wt), takes=20)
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
    """働く範囲: 読んだ PR の確認が要らない起動は、祖先の古い head を読んでも待たずに進む。"""
    hub.port = port = Scripted(clock, _old(wt), seeded=True)
    fake = Fake(tmp_path / "st", dict(QUIET))
    _, got = _run(capsys, monkeypatch, fake, wt)
    assert (got["status"], sorted(fake.calls), clock.waits) == ("ok", ["codex", "kiro"], [])
    assert port.listed == 1


def test_saved_rounds_without_a_target_stop_before_reading_again(
    wt: Path, tmp_path: Path, capsys, monkeypatch, hub, clock: Clock
) -> None:
    """働く範囲: 対象のリポジトリの記録が無く保存済みのラウンドがある状態は、読み直さずにその理由で止まる。"""
    hub.port = Scripted(clock, _old(wt))
    state_dir = tmp_path / "st"
    state_dir.mkdir()
    store.write_object(store.state_pr(state_dir, PR).path, {store.ROUNDS: [{"round": 1, "verdict": fin.CONVERGED, "head": _old(wt)}]})
    fake = Fake(state_dir, dict(QUIET))
    _, got = _run(capsys, monkeypatch, fake, wt)
    assert (got["cause"]["kind"], fake.calls, clock.waits) == ("precondition", [], [])
    assert store.target_unknown(state_dir) in got["summary"]
