"""マシン間で Issue のロックと順番を共有する（#5926）: 2 つの queue が同じリポジトリを回しても同じ Issue を同時に流さず、
取り合いに負けたら止まりにせず次へ進み、見つけた順序は blocked by に入って別のマシンの queue も流さない。

保存先は bare のリポジトリ（GitHub の代わり）で、2 台のマシンはそれぞれの clone とマシンの名前を持つ queue で表す。
`ndf run` の起動の代わりに、本物のロック（`domains.run.lock`）を掛ける。"""

from __future__ import annotations

import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from ndf.adapters import git as git_adapter
from ndf.domains.queue import plan, shape
from ndf.domains.queue import world as world_mod
from ndf.domains.run import lock

from .test_queue_plan import MAIN, Fake, answer


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def origin(tmp_path: Path) -> Path:
    seed = tmp_path / "seed"
    seed.mkdir()
    (seed / "a.txt").write_text("0\n")
    _git(seed, "init", "-q", "-b", "main")
    _git(seed, "add", "-A")
    _git(seed, "commit", "-q", "-m", "始め")
    _git(tmp_path, "clone", "-q", "--bare", str(seed), "origin.git")
    return tmp_path / "origin.git"


class Machine(Fake):
    """1 台のマシンの queue の外の口。ロックは本物を読み、`ndf run` の起動の代わりにロックを掛ける。"""

    def __init__(self, origin: Path, who: str, answers: list[dict[str, Any]], concurrency: int = 1):
        super().__init__(answers, concurrency)
        clone = origin.parent / who
        _git(origin.parent, "clone", "-q", str(origin), str(clone))
        self.g, self.who, self.stale = git_adapter.Git(clone), who, False

    def locks(self, main: str, mine: Any) -> dict[int, str]:
        return {} if self.stale else lock.running_elsewhere(lock.read_locks(self.g, "origin"), self.who)

    def launch(self, main: str, number: int) -> None:
        got = lock.take_lock(self.g, "origin", number, self.who)
        if got.lock is None:  # ndf run は他のマシンが流していると止まる
            self.states[number] = ("stopped", "lock", f"他のマシン {got.holder.machine if got.holder else '?'} が流している")
            self.calls.append(("lost", number))
        else:
            self.calls.append(("launch", number))


def test_2_つの_queue_が同じリポジトリを回しても同じ_Issue_を同時に流さない(tmp_path: Path, origin: Path) -> None:
    a = Machine(origin, "a", [answer(queue=[1, 2])])
    b = Machine(origin, "b", [answer(queue=[1, 2])])
    plan.turn(tmp_path / "qa", a, [MAIN])
    state = plan.turn(tmp_path / "qb", b, [MAIN])
    assert [c for c in a.calls if c[0] == "launch"] == [("launch", 1)]
    assert [c for c in b.calls if c[0] == "launch"] == [("launch", 2)]  # a が流している 1 を飛ばす
    assert state["repos"][MAIN]["locked"] == [{"issue": 1, "machine": "a"}]


def test_取り合いに負けた_queue_は止まりにせず待ち行列へ戻して次の_Issue_へ進む(tmp_path: Path, origin: Path) -> None:
    a = Machine(origin, "a", [answer(queue=[1])])
    b = Machine(origin, "b", [answer(queue=[1, 2])])
    plan.turn(tmp_path / "qa", a, [MAIN])
    b.stale = True  # a が掛ける前に読んだ
    plan.turn(tmp_path / "qb", b, [MAIN])
    assert b.calls[-1] == ("lost", 1)
    b.stale, b.calls = False, []
    state = plan.turn(tmp_path / "qb", b)
    entry = state["repos"][MAIN]
    assert b.calls == [("launch", 2)]  # 判断を回さず（止まりの出来事にしない）、次の Issue を流す
    assert (entry["running"], entry["queue"], entry["stuck"]) == ([2], [1], [])  # 1 はロックが外れたら流す


def test_並べた後に別のマシンが閉じた_Issue_は_ロックが外れても待ち行列へ戻らず判断も回さない(tmp_path: Path, origin: Path) -> None:
    b = Machine(origin, "b", [answer(queue=[1, 2, 3])])
    theirs = lock.take_lock(b.g, "origin", 1, "a").lock
    assert theirs is not None
    entry = plan.turn(tmp_path / "qb", b, [MAIN])["repos"][MAIN]
    assert (entry["running"], entry["queue"]) == ([2], [1, 3])
    lock.unlock(b.g, "origin", theirs)  # a が 1 を閉じてロックを外した
    b.states[2], b.calls = ("done", None, None), []
    plan.turn(tmp_path / "qb", b)
    assert b.calls == [("launch", 1)]
    b.states[1], b.calls = (
        ("skipped_closed", None, "Issue が閉じているので流さない"),
        [],
    )  # ndf run がロックを取ってから読み、流さずに終えた
    entry = plan.turn(tmp_path / "qb", b)["repos"][MAIN]
    assert b.calls == [("launch", 3)]
    assert (entry["running"], entry["queue"], entry["stuck"]) == ([3], [], [])


def test_並べただけの_Issue_にはロックが掛からない(tmp_path: Path, origin: Path) -> None:
    a = Machine(origin, "a", [answer(queue=[1, 2, 3])])
    plan.turn(tmp_path / "qa", a, [MAIN])
    assert set(lock.read_locks(a.g, "origin")) == {1}  # 流している 1 だけ。待ち行列の 2・3 には掛けない


def test_期限の切れたロックが多数あっても_queue_が取り直すのは空いたスロットの数まで(tmp_path: Path, origin: Path) -> None:
    numbers = [1, 2, 3, 4, 5, 6]
    a = Machine(origin, "a", [answer(queue=numbers)], concurrency=2)
    for number in numbers:
        assert lock.take_lock(a.g, "origin", number, "b", datetime(2020, 1, 1, tzinfo=timezone.utc)).lock is not None

    def mine() -> set[int]:
        return {n for n, held in lock.read_locks(a.g, "origin").items() if held.machine == "a"}

    entry = plan.turn(tmp_path / "qa", a, [MAIN])["repos"][MAIN]
    assert (entry["running"], entry["queue"], mine()) == ([1, 2], [3, 4, 5, 6], {1, 2})  # 取り直した Issue は流している
    done = lock.read_locks(a.g, "origin")[1]
    assert lock.unlock(a.g, "origin", done)  # 1 を流し終えた ndf run がロックを外した
    a.states[1] = ("done", None, None)
    entry = plan.turn(tmp_path / "qa", a)["repos"][MAIN]
    assert (entry["running"], entry["queue"], mine()) == ([2, 3], [4, 5, 6], {2, 3})


def test_queue_が見つけた順序は_blocked_by_に入り_別のマシンの_queue_も_blocked_な_Issue_を流さない(tmp_path: Path) -> None:
    found = [{"issue": 2, "by": 1, "evidence": "2 は 1 の関数を使う"}]
    a = Fake([answer(queue=[2, 3], blocked_by=found)], concurrency=2)
    state = plan.turn(tmp_path / "qa", a, [MAIN])
    assert ("block", 2, 1) in a.calls
    assert [c for c in a.calls if c[0] == "launch"] == [("launch", 3)]
    assert state["repos"][MAIN]["blocked"] == [2]
    b = Fake([answer(queue=[2, 4])], concurrency=2)
    b.blocked = lambda main: [2]  # type: ignore[method-assign]  # GitHub の開いた blocked by が残る Issue
    plan.turn(tmp_path / "qb", b, [MAIN])
    assert [c for c in b.calls if c[0] == "launch"] == [("launch", 4)]


class Hub:
    """`closed` の Issue が閉じている GitHub。`unread` の Issue は読めない。"""

    repo = "o/r"

    def __init__(self, closed: set[int], unread: set[int]):
        self.closed, self.unread, self.unmarked = closed, unread, []  # type: ignore[var-annotated]

    def rest(self, method: str, path: str, payload: Any = None) -> Any:
        number = int(path.split("/")[5])
        if method == "DELETE":
            return self.unmarked.append(number)
        if number in self.unread:
            raise RuntimeError("届かない")
        return {"state": "closed" if number in self.closed else "open"}


def test_queue_は持ち続ける_Issue_のロックだけを延ばし_閉じた_Issue_のロックは外す(
    tmp_path: Path, origin: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _git(tmp_path, "clone", "-q", str(origin), "a")
    main, g = tmp_path / "a", git_adapter.Git(tmp_path / "a")
    at = datetime.now(timezone.utc) - timedelta(hours=1)
    before = {n: lock.take_lock(g, "origin", n, "a", at).lock for n in range(1, 9)}
    before[9] = lock.take_lock(g, "origin", 9, "b", at).lock
    monkeypatch.setenv(lock.MACHINE_ENV, "a")
    hub, world = Hub(closed={2, 6, 7, 9}, unread={4}), world_mod.World(1)
    monkeypatch.setattr(world, "_hub", lambda _main: hub)
    monkeypatch.setattr(world, "_run_folder", lambda _main: tmp_path / "run")
    rows = [{"name": "#7", "result": "running"}]
    monkeypatch.setattr(world_mod.report, "progress_rows", lambda folder, numbers: rows)
    entry = {**shape.new_entry(), "running": [1, 7], "again": [1], "queue": [5], "blocked": [5, 8]}
    entry["stuck"] = [{"issue": n} for n in (2, 3, 4)]
    assert world.locks(str(main), shape.locks_to_renew(entry)) == {9: "b"}
    after = lock.read_locks(g, "origin")
    assert set(after) == {1, 3, 4, 5, 7, 8, 9}  # 閉じた 2 と、計画に無い閉じた 6 は外れる。片付けの途中の 7 と他のマシンの 9 は残る
    assert {n for n in after if after[n] != before[n]} == {1, 3, 4, 7, 8}  # 待ち行列の 5 は延ばさない
    assert hub.unmarked == [2, 6]
