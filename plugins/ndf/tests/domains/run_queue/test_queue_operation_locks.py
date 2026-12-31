"""運用の Issue を渡すときのマシン間のロック（#7175）: 2 台のマシンの計画が、同じ運用の Issue を両方のオーガナイザーへ渡さない。

保存先は bare のリポジトリで、ロックの読み書きは本物の外の口（`own_locks.LockOps`）が行う。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from ndf.adapters import git as git_adapter
from ndf.domains.queue import operations, own_locks, plan, shape, verifications
from ndf.domains.run import lock, owners, plan_identity

from .test_queue_lock import _git, origin  # noqa: F401 fixture を持ち込む
from .test_queue_operations import BODY, Fake, _launched
from .test_queue_plan import MAIN, _close, _quick_rest, answer  # noqa: F401 自動で使う fixture も持ち込む


class Machine(own_locks.LockOps, Fake):
    """マシン `who` の計画の外の口。運用の Issue 5 を持ち、`ndf run` は動いていない。"""

    def __init__(self, origin: Path, who: str, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
        super().__init__([answer(queue=[5, 6])], concurrency=1)
        _git(origin.parent, "clone", "-q", str(origin), str(origin.parent / who))
        self.g, self.who, self.patch, self.folder = git_adapter.Git(origin.parent / who), who, monkeypatch, origin.parent / f"q{who}"
        self.marked = {5: BODY}
        self._books: dict[str, owners.Book] = {}
        # 2 台は同じパスと保存先の名前を使うので、識別値はマシンの名前で分ける
        monkeypatch.setattr(own_locks.plan_identity, "current", lambda _main: plan_identity.Plan(f"plan-{lock.machine()}", lock.machine()))

    def _git(self, main: str) -> git_adapter.Git:
        return self.g

    def _rows(self, main: str, numbers: Any) -> list[dict[str, Any]]:
        return []

    def _watch(self, main: str) -> dict[str, Any]:
        return {"alive": lambda number: False, "started": lambda number: None}

    def _issues(self, main: str) -> Any:
        world = self

        class Issues:
            def is_closed(self, number: int) -> bool:
                return number in world.closed

        return Issues()

    def turn(self, *repos: str) -> dict[str, Any]:
        """このマシンの名前で計画を 1 周流し、リポジトリの項目を返す。"""
        self.patch.setenv(lock.MACHINE_ENV, self.who)
        return dict(plan.turn(self.folder, self, list(repos))["repos"][MAIN])  # type: ignore[arg-type]

    def observe(self, entry: dict[str, Any]) -> dict[int, lock.Lock]:
        """周の初めのロックの読み書きだけを行い、保存先に残るロックを返す。"""
        self.patch.setenv(lock.MACHINE_ENV, self.who)
        self.locks(MAIN, shape.handed_issues(entry))
        return lock.read_locks(self.g, "origin")


@pytest.fixture
def pair(origin: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Machine, Machine]:  # noqa: F811
    return Machine(origin, "a", monkeypatch), Machine(origin, "b", monkeypatch)


def _handed(*numbers: int) -> dict[str, Any]:
    return {**shape.new_entry(), shape.HANDED: [{"issue": n, "answer": None} for n in numbers]}


def test_一方のマシンが渡した運用の_Issue_は_もう一方が渡さずキューに残し_ほかの_Issue_を流す(pair: tuple[Machine, Machine]) -> None:
    a, b = pair
    assert shape.handed_issues(a.turn(MAIN)) == [5]
    entry = b.turn(MAIN)
    assert (shape.handed_issues(entry), entry["queue"], _launched(b)) == ([], [5], [6])
    assert [(row["issue"], row["machine"]) for row in entry["locked"]] == [(5, "a")]


def test_周の初めに読んだ後で取られたロックは_渡す直前の取り合いで負け_少し待ってから選び直す(
    pair: tuple[Machine, Machine], monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b = pair
    a.turn(MAIN)
    monkeypatch.setattr(b, "locks", lambda main, handed=(): {})  # a が取る前に読んだ
    entry = b.turn(MAIN)
    assert (shape.handed_issues(entry), entry["queue"], entry["stuck"]) == ([], [5], [])
    assert operations.postponed_issues(entry) == {5}  # 休まずに取り直し続けない


def test_渡している間はロックを延ばし_渡すのをやめると期限を待たずに外す(pair: tuple[Machine, Machine]) -> None:
    a, b = pair
    taken = datetime.now(timezone.utc) - timedelta(seconds=lock.limits.seconds(lock.LIMIT) / 2)
    before = {n: lock.take_lock(a.g, "origin", n, "a", taken, lock.Mark(shape.HANDED)).lock for n in (5, 7)}
    after = a.observe(_handed(5))
    assert set(after) == {5}  # 渡すのをやめた 7 は外れる
    assert before[5] is not None and after[5].expires > before[5].expires
    entry = _handed(5)
    operations.postpone(entry, 5, "2999-01-01T00:00:00+00:00")
    assert a.observe(entry) == {}
    assert b.lock_operation(MAIN, 5)


def test_渡している_Issue_のロックが消えていたら取り直す(pair: tuple[Machine, Machine]) -> None:
    after = pair[0].observe(_handed(5))
    assert (after[5].machine, after[5].step) == ("a", shape.HANDED)


def test_計画が止まっている間に別のマシンが取り直したら_リクエストを取り下げてキューへ戻す(
    pair: tuple[Machine, Machine], monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b = pair
    a.turn(MAIN)
    held = lock.read_locks(a.g, "origin")[5]
    after = datetime.fromisoformat(held.expires) + timedelta(seconds=1)
    assert owners.claim_issue(b.g, "origin", 5, plan_identity.Plan("plan-b", "b"), after).took_over is not None
    assert lock.take_lock(b.g, "origin", 5, "b", after, lock.Mark(shape.HANDED, "plan-b")).lock is not None
    retracted: list[int] = []
    monkeypatch.setattr(verifications, "retract_requests", lambda main, number, why: retracted.append(number))
    a.states[6] = ("done", None, None)
    a.answers.append(answer(queue=[5, 8]))
    entry = a.turn()
    assert (shape.handed_issues(entry), entry["queue"], retracted) == ([], [5], [5])


def test_ロックを取る前に別のマシンが閉じた_Issue_と_保存先に届かない_Issue_は渡さない(
    pair: tuple[Machine, Machine], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b = pair
    monkeypatch.setenv(lock.MACHINE_ENV, "a")
    a.closed.add(5)
    assert operations.take_operation(a, MAIN, 5)["retry_at"] is not None
    assert a.observe(_handed()) == {}  # 取ったロックは次の周が外す
    _git(tmp_path / "b", "remote", "set-url", "origin", str(tmp_path / "none.git"))
    real = lock.limits.value
    monkeypatch.setattr(lock.limits, "value", lambda name, key: 0 if (name, key) == (lock.LIMIT, "interval") else real(name, key))
    assert operations.take_operation(b, MAIN, 5)["retry_at"] is not None
