"""マージの列で、衝突を解いて CI を待つのを 1 件だけにし、マージできる PR を先に通す（#6820）。"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from ndf.adapters import git as git_adapter
from ndf.domains.run import flow, order
from ndf.domains.run.outside import Answer, Behind, Failed, Outside
from ndf.domains.run.spend import Spend

from .conftest import git
from .test_run import Fake, drive
from .test_run_order import _in_line, _put, _swap_sleep

FILES = ["a.txt"]


def _keep(job: flow.Job, change: Callable[[flow.Job], None]) -> None:
    """押さえを変えて記録に残し、ほかの Issue から読めるようにする。"""
    change(job)
    flow.keep(job)


def _waits(monkeypatch: pytest.MonkeyPatch, *steps_: Callable[[], None]) -> list[int]:
    """待つたびに `steps_` を順に行う。待った回数を並びの長さで返す。"""
    todo, seen = list(steps_), []

    def sleep(_seconds: float) -> None:
        seen.append(1)
        todo.pop(0)()

    _swap_sleep(monkeypatch, sleep)
    return seen


def _merged(folder: Path, number: int) -> Callable[[], None]:
    return lambda: _put(folder, number, status="done", hold=None)


def test_待つ上限を過ぎても_動いている先の_PR_を追い越さず_1_件ずつ進む(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """3 件が同時に衝突を解いた原因: 上限を過ぎた PR が、先の PR が解いている間に一度に進んでいた。"""
    first, second, third = (_in_line(tmp_path, n, n) for n in (1, 2, 3))
    _keep(first, order.start_landing)
    seen = _waits(monkeypatch, _merged(tmp_path, 1), _merged(tmp_path, 2))
    order.wait_turn(third, FILES, 0, 30)
    assert len(seen) == 2
    assert order.ahead(second, FILES) == []


def test_衝突を解いて押さえ直しても_CI_の失敗を直して戻った先の_PR_に順番を渡さない(tmp_path: Path) -> None:
    returned, resolver = _in_line(tmp_path, 1, 1), _in_line(tmp_path, 2, 2)
    _keep(returned, order.step_aside)
    _keep(resolver, order.start_landing)
    _keep(resolver, lambda job: order.claim_turn(job, FILES))  # 衝突を解いて戻った
    _keep(returned, lambda job: order.claim_turn(job, FILES))  # CI の失敗を直して戻った
    assert (order.ahead(returned, FILES), order.ahead(resolver, FILES)) == ([2], [])


class Line(Fake):
    """同じ行を変えた PR が共有する GitHub の代わり。#7 の CI だけを 1 回落とし、衝突を解く AI の同時の数を数える。"""

    def __init__(self, main: Path, number: int, shared: SimpleNamespace):
        super().__init__(main)
        self.number, self.shared = number, shared

    def ask(self, prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
        conflicted = "と衝突" in prompt.split("# 失敗の記録")[-1] or "<<<<<<<" in (worktree / "a.txt").read_text()
        self.calls.append("ask")
        (worktree / "a.txt").write_text(f"#{self.number} の {self.calls.count('ask')} 回目\n")
        shared = self.shared
        if conflicted:
            with shared.lock:
                shared.resolving.add(self.number)
                shared.peak.append(sorted(shared.resolving))
            if self.number == 7:
                shared.seven_back.set()
            shared.first_resolving.set()
            assert shared.seven_back.wait(30)  # #7 が列へ戻って、待つか自分も解き始めるまで解き続ける
            with shared.lock:
                shared.resolving.discard(self.number)
        elif "e2e が落ちた" in prompt:
            shared.fixing.set()
            assert shared.first_resolving.wait(30)  # 直す間に #8 がマージされ、#9 が衝突を解き始める
        return Answer("要約", "題", Spend(0.5))

    def merge(self, pr: int, head: str, checks: object, seconds: float, interval: float, method: Optional[str] = None) -> None:
        shared = self.shared
        if self.number == 7 and not shared.fixing.is_set():
            shared.seven_landing.set()
            assert shared.both_waiting.wait(30)
            raise Failed("CI が落ちた", "e2e が落ちた")
        with shared.lock:
            hub = shared.hub
            git(hub, "fetch", "-q")
            git(hub, "reset", "-q", "--hard", "origin/main")
            if git_adapter.Git(hub).attempt("merge", "--no-ff", "-m", "merge", head).returncode != 0:
                git(hub, "merge", "--abort")
                raise Behind("衝突している")
            git(hub, "push", "-q", "origin", "HEAD:main")
            shared.merged.append(self.number)


def test_先頭が_CI_の失敗を直す間に後ろがマージされて戻っても_衝突を解くのは同時に_1_件で済む(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """2026-12-21 の #1596 の形。"""
    hub = repo.parent / "hub"
    git(repo.parent, "clone", "-q", str(repo.parent / "origin.git"), str(hub))
    events = {n: threading.Event() for n in ("seven_landing", "both_waiting", "fixing", "first_resolving", "seven_back")}
    shared = SimpleNamespace(hub=hub, lock=threading.RLock(), resolving=set(), peak=[], merged=[], gave_up=[], **events)
    waiting: set[int] = set()
    ident: dict[int, int] = {}
    late = [0.0]

    def sleep(_seconds: float) -> None:
        number = ident[threading.get_ident()]
        waiting.add(number)
        if {8, 9} <= waiting:
            shared.both_waiting.set()
        if number == 7:
            late[0] += 1e6  # 待つ上限を過ぎた
            shared.gave_up.append(1)
            if len(shared.gave_up) >= 3:  # 上限を過ぎた後に読み直しても待っている
                shared.seven_back.set()
        time.sleep(0.02)

    def run(number: int) -> dict:
        ident[threading.get_ident()] = number
        return drive(repo, Line(repo, number, shared), number)

    _swap_sleep(monkeypatch, sleep)
    monkeypatch.setattr(order.time, "monotonic", lambda: late[0])
    with ThreadPoolExecutor(3) as pool:
        runs = [pool.submit(run, 7)]
        assert shared.seven_landing.wait(30)
        runs += [pool.submit(run, n) for n in (8, 9)]
        got = [r.result(90) for r in runs]
    assert [d["status"] for d in got] == ["done"] * 3
    assert max(map(len, shared.peak)) == 1, shared.peak


def test_いまマージできる_PR_は_衝突を解いている相手を待たない(tmp_path: Path) -> None:
    resolver, green = _in_line(tmp_path, 1, 1), _in_line(tmp_path, 2, 2)
    _keep(resolver, order.start_landing)
    _keep(resolver, order.start_resolving)
    asked: list[bool] = []
    assert (
        order.wait_turn(green, FILES, 60, 60, overtaking=order.Overtaking(lambda repaired: not asked.append(repaired)))
        is order.Turn.OVERTAKE
    )
    assert asked == [False]
    _keep(green, order.start_landing)
    _keep(resolver, lambda job: order.claim_turn(job, FILES))
    assert order.ahead(resolver, FILES) == [2]  # 解き終えた相手は、追い越した PR のマージを待つ


def test_CI_の失敗を直して戻った_PR_は_CI_の結果を待たずに追い越せる(tmp_path: Path) -> None:
    resolver, returned = _in_line(tmp_path, 1, 1), _in_line(tmp_path, 2, 2)
    _keep(resolver, order.start_landing)
    _keep(resolver, order.start_resolving)
    _keep(returned, order.step_aside)
    order.claim_turn(returned, FILES)
    assert order.wait_turn(returned, FILES, 60, 60, overtaking=order.Overtaking(lambda repaired: repaired)) is order.Turn.OVERTAKE


def test_CI_を待ってマージする相手は追い越さない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    landing, green = _in_line(tmp_path, 1, 1), _in_line(tmp_path, 2, 2)
    _keep(landing, order.start_landing)
    seen = _waits(monkeypatch, _merged(tmp_path, 1))
    assert order.wait_turn(green, FILES, 60, 60, overtaking=order.Overtaking(lambda _repaired: True)) is order.Turn.MINE
    assert len(seen) == 1


def test_急ぎの_PR_もマージできるなら後の_PR_は急ぎを先に通し_マージできなければ追い越す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    resolver, green, urgent = (_in_line(tmp_path, n, n) for n in (1, 2, 3))
    _keep(resolver, order.start_landing)
    _keep(resolver, order.start_resolving)
    assert order.move_first(urgent) is None

    def urgent_conflicts() -> None:  # 急ぎの #3 も順番を待ち、衝突していると分かる
        assert not order._can_overtake(urgent, order._claims_before(urgent, FILES), lambda _repaired: False)
        flow.keep(urgent)

    seen = _waits(monkeypatch, urgent_conflicts)
    assert order.wait_turn(green, FILES, 60, 60, overtaking=order.Overtaking(lambda _repaired: True)) is order.Turn.OVERTAKE
    assert len(seen) == 1  # 急ぎがマージできないと分かるまでは待つ


def _conflicting(repo: Path, tmp_path: Path, outside: Fake, file: str) -> None:
    """#7 が `file` の変更を持つマージ先とぶつかる（`a.txt` なら衝突、ほかは衝突しない）ように、CI を待つ間にマージ先を進める。"""
    other = tmp_path / "other"
    git(tmp_path, "clone", str(tmp_path / "origin.git"), str(other))
    outside.merge_errors = [Behind("遅れている")]
    real = outside.merge

    def merge(*args: Any, **kw: Any) -> None:
        if outside.merge_errors:
            (other / file).write_text("other\n")
            git(other, "add", "-A")
            git(other, "commit", "-m", "別の変更")
            git(other, "push")
        real(*args, **kw)

    outside.merge = merge  # type: ignore[method-assign]


@pytest.mark.parametrize(("file", "counts"), [("a.txt", (0, 1)), ("b.txt", (1, 0))])
def test_前の_CI_が落ちた_PR_は_失敗も_AI_に直させてから_push_する(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, file: str, counts: tuple[int, int]
) -> None:
    """衝突すれば解くのと一緒に、衝突しなくても直す工程で直す。CI を待つのは、直した後の先頭だけ。"""
    fallen: list[str] = []

    def fallen_log(self: Outside, head: str, checks: Sequence[str]) -> str:
        fallen.append(head)
        return "e2e のシャード 6 が落ちた"

    monkeypatch.setattr(Outside, "fallen_log", fallen_log)
    outside = Fake(repo)
    _conflicting(repo, tmp_path, outside, file)
    data = drive(repo, outside)
    assert (data["status"], (data["repairs"], data["conflicts"])) == ("done", counts)
    assert "e2e のシャード 6 が落ちた" in outside.prompts[1]
    assert len(outside.heads) == 2 and fallen == outside.heads[:1]  # 直す前に push した先頭は、落ちたもの 1 つだけ


def test_追い越してもマージできなければ_衝突を解かずに自分の番まで待つ(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = repo / ".ndf/run"
    folder.mkdir()
    resolver = _in_line(folder, 1, 1)
    _keep(resolver, order.start_landing)
    _keep(resolver, order.start_resolving)
    monkeypatch.setattr(Outside, "can_merge", lambda *_a: True)
    outside = Fake(repo)
    _conflicting(repo, tmp_path, outside, "a.txt")
    asked: list[int] = []

    def resolved() -> None:
        asked.append(outside.calls.count("ask"))
        with ThreadPoolExecutor(1) as other:  # #7 の工程の中からは、ほかの Issue の記録を書けない
            other.submit(_merged(folder, 1)).result()

    _waits(monkeypatch, resolved)
    data = drive(repo, outside)
    assert (data["status"], asked) == ("done", [1])  # 待ち始めたとき、AI は実装の 1 回しか呼ばれていない
    assert outside.calls.count("merge") == 2


def _check(name: str, conclusion: str) -> dict[str, Any]:
    times = {"started_at": "2026-12-21T12:00:00Z", "completed_at": "2026-12-21T12:30:00Z"}
    return {"id": 9, "name": name, "status": "completed", "conclusion": conclusion, **times}


@pytest.mark.parametrize(
    ("head", "mergeable", "conclusion", "repaired", "want"),
    [
        ("new", True, "success", False, True),
        ("new", True, "failure", False, False),
        ("new", True, "failure", True, True),  # 直して戻った PR は、新しい CI の結果を待たない
        ("new", False, "success", True, False),  # 衝突している
        ("new", None, "success", False, False),  # GitHub が衝突を計算している
        ("old", True, "success", False, False),  # push した先頭がまだ届いていない
    ],
)
def test_いまマージできるのは_衝突が無く必須のチェックが通ったとき(
    monkeypatch: pytest.MonkeyPatch, head: str, mergeable: Optional[bool], conclusion: str, repaired: bool, want: bool
) -> None:
    monkeypatch.undo()  # 共通の差し替えを外し、本物の読み取りを確かめる
    hub = SimpleNamespace(
        pull=lambda pr: SimpleNamespace(head_sha=head, mergeable=mergeable),
        check_runs=lambda sha: [_check("e2e", conclusion)],
        job_log=lambda job: "落ちたログ",
    )
    out = Outside(Path("."), "o/r", "Read")
    out._hub = lambda: hub  # type: ignore[method-assign,assignment,return-value]
    assert out.can_merge(70, "new", ["e2e"], repaired) is want
    assert (out.fallen_log("new", ["e2e"]) is not None) == (conclusion == "failure")
