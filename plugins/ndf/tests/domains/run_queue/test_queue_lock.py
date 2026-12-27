"""マシン間で Issue のロックと順番を共有する（#5926）: 2 つの queue が同じリポジトリを回しても同じ Issue を同時に流さず、
取り合いに負けたら止まりにせず次へ進み、見つけた順序は blocked by に入って別のマシンの queue も流さない。

保存先は bare のリポジトリ（GitHub の代わり）で、2 台のマシンはそれぞれの clone とマシンの名前を持つ queue で表す。
`ndf run` の起動の代わりに、本物のロック（`domains.run.lock`）を掛ける。"""

from __future__ import annotations

import subprocess
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from ndf.adapters import git as git_adapter
from ndf.domains.queue import observe, plan, status
from ndf.domains.queue import world as world_mod
from ndf.domains.run import lock

from .test_queue_plan import MAIN, Fake, _close, answer  # noqa: F401 自動で使う fixture も持ち込む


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

    def locks(self, main: str, handed: Any = ()) -> dict[int, lock.Lock]:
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
    assert [(lk["issue"], lk["machine"]) for lk in state["repos"][MAIN]["locked"]] == [(1, "a")]


def test_取り合いに負けた_queue_は止まりにせずキューへ戻して次の_Issue_へ進む(tmp_path: Path, origin: Path) -> None:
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


def test_並べた後に別のマシンが閉じた_Issue_は_ロックが外れてもキューへ戻らず判断も回さない(tmp_path: Path, origin: Path) -> None:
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
    assert set(lock.read_locks(a.g, "origin")) == {1}  # 流している 1 だけ。キューの 2・3 には掛けない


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


def test_取り合いに負けた_Issue_が既にキューにあれば_重ねて入れない(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1])], concurrency=1)
    state = plan.turn(tmp_path, world, [MAIN])
    entry = {**state["repos"][MAIN], "queue": [2, 1], "locked": [{"issue": 1, "machine": "a"}]}
    assert observe._sort_run(entry, 1, "stopped", "lock", "他のマシン a が流している", 3) == (False, None)
    assert (entry["queue"], entry["stuck"]) == ([2, 1], [])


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


def _queue_world(main: Path, hub: Hub, rows: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch) -> world_mod.World:
    """マシン a の本物の外の口。GitHub は `hub`、`ndf run` の記録は `rows`。"""
    monkeypatch.setenv(lock.MACHINE_ENV, "a")
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_hub", lambda _main: hub)
    monkeypatch.setattr(world, "_run_folder", lambda _main: main.parent / "run")
    monkeypatch.setattr(world_mod.report, "progress_rows", lambda folder, numbers: rows)
    return world


def test_queue_は動いている_ndf_run_のロックだけを延ばし_閉じた_Issue_のロックは外す(
    tmp_path: Path, origin: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _git(tmp_path, "clone", "-q", str(origin), "a")
    g, now = git_adapter.Git(tmp_path / "a"), datetime.now(timezone.utc)
    taken = now - timedelta(seconds=lock.limits.seconds(lock.LIMIT) / 2)  # 期限の中
    before = {n: lock.take_lock(g, "origin", n, "a", taken).lock for n in range(1, 8)}
    before[9] = lock.take_lock(g, "origin", 9, "b", taken).lock
    hub, moved = Hub(closed={2, 6, 7, 9}, unread={4}), (now - timedelta(minutes=3)).isoformat()
    rows = [
        {"name": "#1", "result": "running", "step": "build", "updated_at": moved, "reason": None},
        {"name": "#3", "result": "stopped", "step": "check", "updated_at": moved, "reason": "検査が落ちた"},
        {"name": "#4", "result": "waiting", "step": "approve_merge", "updated_at": moved, "reason": "承認を待つ"},
        {"name": "#5", "result": "running", "step": "check", "updated_at": (now - timedelta(days=1)).isoformat()},  # 進んでいない
        {"name": "#7", "result": "running", "step": "cleanup", "updated_at": moved, "reason": None},
    ]
    world = _queue_world(tmp_path / "a", hub, rows, monkeypatch)
    assert set(world.locks(str(tmp_path / "a"))) == {9}
    after = lock.read_locks(g, "origin")
    assert set(after) == {1, 3, 4, 5, 7, 9}  # 閉じた 2・6 は外れる。片付けの途中の 7 と他のマシンの 9 は残る
    assert {n for n in after if after[n] != before[n]} == {1, 7}  # 止まった 3・承認待ちの 4・進んでいない 5 は延ばさない
    assert (after[1].step, after[1].progressed_at) == ("build", moved)
    assert hub.unmarked == [2, 6]


def test_止まった_Issue_のロックは_周を重ねても延びず_期限の後に別のマシンが取り直せる(
    tmp_path: Path, origin: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _git(tmp_path, "clone", "-q", str(origin), "a")
    _git(tmp_path, "clone", "-q", str(origin), "b")
    a, b = git_adapter.Git(tmp_path / "a"), git_adapter.Git(tmp_path / "b")
    held = lock.take_lock(a, "origin", 3, "a").lock
    assert held is not None
    held = lock.renew(a, "origin", replace(held, turn={"since": "前", "files": ["a.txt"]}))  # 落ちた ndf run が押さえを残した
    assert held is not None
    rows = [{"name": "#3", "result": "stopped", "step": "merge", "updated_at": held.at, "reason": "落ちた"}]
    world = _queue_world(tmp_path / "a", Hub(closed=set(), unread=set()), rows, monkeypatch)
    for _ in range(2):
        world.locks(str(tmp_path / "a"))
    left = lock.read_locks(b, "origin")[3]
    assert (left.turn, left.expires) == (None, held.expires)  # 押さえは消え、期限は延びない
    expired = datetime.fromisoformat(held.expires)
    assert set(lock.running_elsewhere({3: left}, "b", expired - timedelta(seconds=1))) == {3}
    assert lock.running_elsewhere({3: left}, "b", expired) == {}
    assert lock.take_lock(b, "origin", 3, "b", expired).lock is not None


def test_他のマシンの工程と最後に進んだ時刻が_status_に出る(tmp_path: Path, origin: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    a, b = Machine(origin, "a", []), Machine(origin, "b", [answer(queue=[1, 2])])
    taken = lock.take_lock(a.g, "origin", 1, "a").lock
    assert taken is not None
    held = lock.Held(a.g, "origin", taken)
    assert held.keep("check")
    state = plan.turn(tmp_path / "qb", b, [MAIN])
    monkeypatch.setattr(status.plan, "last_cycle", lambda _folder: plan.Cycle("queue-cycle-1", "SUCCESS", 1, state))
    monkeypatch.setattr(status, "stopping_runs", lambda _main, _entry: 0)
    monkeypatch.setattr(status, "running_facts", lambda _main, _entry: {"reason": {}, "merge_phase": {}})
    (item,) = [i for i in status.state_result("queue", tmp_path, None)["items"] if i["result"] == "locked"]
    assert item["name"] == "#1" and held.lock.progressed_at is not None
    assert item["holder"] == {"machine": "a", "step": "check", "progressed_at": held.lock.progressed_at}
    assert "check" in item["reason"] and held.lock.progressed_at in item["reason"]


def test_子の_Issue_を持つ_Issue_は_並んでいても判断が選んでも流さない(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1, 2, 3])])
    world.with_children = {1}
    state = plan.turn(tmp_path, world, [MAIN])
    assert [c for c in world.calls if c[0] == "launch"] == [("launch", 2), ("launch", 3)]
    assert state["repos"][MAIN]["queue"] == [] and any("#1 " in e for e in state["judgments"][-1]["errors"])
    entry = {**state["repos"][MAIN], "queue": [1, 4]}  # 前のバージョンの計画が並べていた
    observe.observe_repo(world, MAIN, entry, None)
    assert entry["queue"] == [4]


def test_子の_Issue_を持つ_Issue_は_すべて閉じていても_一覧の集計から見分ける(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [
        {"number": 1, "sub_issues_summary": {"total": 14, "completed": 14}},
        {"number": 2, "sub_issues_summary": {"total": 0, "completed": 0}},
        {"number": 3},  # 集計を返さない GitHub
    ]
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_hub", lambda _main: None)
    monkeypatch.setattr(world_mod.trackers.GitHubIssues, "open_rows", lambda _self: rows)
    assert world.parents(MAIN) == [1]
