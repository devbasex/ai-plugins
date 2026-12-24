"""計画で流すと決めた、人か bot が出した開いている PR（#7119）: 計画の順に入り、承認を通って済むと計画から外れる。空なら計画は変わらない。"""

from __future__ import annotations

import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from ndf.adapters.github_pulls import Pull
from ndf.domains.queue import observe, open_pulls, plan, planned_pulls, settle, shape, starts
from ndf.domains.queue import world as world_mod
from ndf.domains.run import quickfix

from .test_queue_plan import MAIN, WAITING, Fake, _close, _entry, _quick_rest, answer  # noqa: F401 自動で使う fixture も持ち込む
from .test_queue_waits import _items

PULL = {"pr": 70, "why": "依存の更新で、CI が通っている"}


class PullFake(Fake):
    """PR の状態と起動を持つ偽の外の口。`merged` はマージされたか閉じられた PR、`unread` が真なら PR を読めない。"""

    def __init__(self, answers: list[dict[str, Any]], concurrency: int = 2):
        super().__init__(answers, concurrency)
        self.merged: set[int] = set()
        self.unread = False

    def pull_open(self, main: str, number: int) -> bool:
        self.calls.append(("pull_open", number))
        if self.unread:
            raise RuntimeError("GitHub に届かない")
        return number not in self.merged

    def launch_pull(self, main: str, number: int) -> None:
        self.calls.append(("launch_pull", number))

    def pull_ended(self, main: str, url: str) -> Optional[str]:
        return None  # 承認を待つ間に、外でマージも閉じもされていない

    def launched(self) -> list[tuple[Any, ...]]:
        return [c for c in self.calls if c[0] in ("launch", "launch_pull", "answer")]


def _first_turn(folder: Path, world: Fake, monkeypatch: pytest.MonkeyPatch, **over: Any) -> dict[str, Any]:
    """リポジトリの計画の項目を `over` にした所から周を 1 つ流し、その計画を返す。"""
    monkeypatch.setattr(plan, "new_entry", lambda: _entry(**over))
    return plan.turn(folder, world, [MAIN])["repos"][MAIN]


def test_計画の項目に入れた_PR_が計画の順に流れ_承認を経てマージされると計画から外れる(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = PullFake([answer(queue=[1, 70, 2])])
    _first_turn(tmp_path, world, monkeypatch, planned_pulls=[PULL])
    assert world.launched() == [("launch", 1), ("launch_pull", 70)]  # 判断が並べた順に、Issue と同じスロットで流す
    world.states[70] = WAITING
    entry = plan.turn(tmp_path, world)["repos"][MAIN]  # 空いたスロットに 2 を流す
    assert ([a["issue"] for a in entry["approvals"]], entry["running"], entry["queue"]) == ([70], [1, 2], [])
    done: list[dict[str, Any]] = []
    resting = threading.Thread(target=lambda: done.append(plan.turn(tmp_path, world)))
    resting.start()
    approve = {"kind": "answer", "repo": MAIN, "target": 70, "head": "abc", "approved": True, "reason": None}
    monkeypatch.setattr(plan.answers, "SHORTEST_HEAD", 3)  # 偽物の材料の先頭は 3 文字
    assert plan.send_message(tmp_path, approve) is not None
    resting.join(60)
    assert world.launched()[-1] == ("answer", 70, True, None)
    world.states[70] = ("done", "merge", None)
    world.merged.add(70)
    entry = done[0]["repos"][MAIN]
    observe.observe_repo(world, MAIN, entry, None)
    planned_pulls.observe_pulls(world, MAIN, entry)
    assert (entry["planned_pulls"], shape.held_here(entry)) == ([], [1, 2])


def test_項目が空なら_PR_を読まず_計画もキューも判断の材料も変わらない() -> None:
    world, entry = PullFake([]), _entry(queue=[1, 2])
    planned_pulls.observe_pulls(world, MAIN, entry)
    assert (entry, world.calls) == (_entry(queue=[1, 2]), [])
    assert open_pulls.planned_material(entry) == {}
    state = {**shape.initial(), "repos": {MAIN: {**entry, "authors": "all"}}}
    assert starts.plan_starts(state, world, False) == [(MAIN, 1, "start"), (MAIN, 2, "start")]


def test_まだ流していない_PR_だけを行の順にキューの後ろへ足し_閉じた_PR_は外す() -> None:
    world = PullFake([])
    world.merged.add(74)
    rows = [{"pr": n, "why": "直す"} for n in (72, 71, 73, 74, 75, 76)]
    stuck = [{"issue": 75, "state": "stopped", "step": "check", "reason": "落ちた"}]
    up = [{"issue": 76, "kind": "stuck", "what": "check", "reason": "直らない"}]
    entry = _entry(planned_pulls=rows, queue=[1, 74], running=[73], stuck=stuck, escalated=up)
    planned_pulls.observe_pulls(world, MAIN, entry)
    planned_pulls.observe_pulls(world, MAIN, entry)
    assert entry["queue"] == [1, 72, 71]  # 2 回読んでも重ねない。流している・止まった・上げた PR は入れ直さない
    assert [row["pr"] for row in entry["planned_pulls"]] == [72, 71, 73, 75, 76]


def test_PR_の状態を読めなければ_計画を変えずに次の周で読み直す() -> None:
    world, entry = PullFake([]), _entry(planned_pulls=[PULL], queue=[1])
    world.unread = True
    planned_pulls.observe_pulls(world, MAIN, entry)
    assert (entry["queue"], entry["planned_pulls"]) == ([1], [PULL])


def test_続きも_PR_として起動し直す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = PullFake([answer()])
    world.states[70] = ("lost", "check", "進めていたプロセスが無い")
    _first_turn(tmp_path, world, monkeypatch, planned_pulls=[PULL], running=[70])
    assert world.launched() == [("launch_pull", 70)]


def test_範囲の外でも開いている_PR_の上限に達していても流し_Issue_は待たせる() -> None:
    full = {"limit": 1, "pulls": [{"pr": 100, "issue": 9}], "skipped": []}
    entry = _entry(planned_pulls=[PULL], queue=[1, 70], authors="write", in_scope=[1], open_pulls=full)
    state = {**shape.initial(), "repos": {MAIN: entry}}
    assert starts.plan_starts(state, PullFake([]), False) == [(MAIN, 70, "start")]
    assert (starts.queue_holds(entry, 1, set()), starts.queue_holds(entry, 70, set())) == ([starts.PULLS_FULL], [])


def test_判断が閉じる_追記すると回答しても_計画で流す_PR_には行わない() -> None:
    world, entry = PullFake([]), _entry(planned_pulls=[PULL], queue=[70], authors="all")
    judged = answer(close=[{"issue": 70, "why": "done", "evidence": "x"}], append=[{"issue": 70, "text": "補足"}])
    errors = settle.settle_answer(world, MAIN, entry, {"answer": judged}, [])
    assert not [c for c in world.calls if c[0] in ("close", "append")]
    assert any("#70" in e for e in errors) and entry["queue"] == [70]


def test_流すと決めた理由が状態に出る(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    [item] = _items(tmp_path, monkeypatch, planned_pulls=[PULL], queue=[70])["items"]
    assert (item["name"], item["result"], item["reason"]) == ("#70", "queued", PULL["why"])


def _world_with(monkeypatch: pytest.MonkeyPatch, state: str, fork: bool) -> tuple[Any, list[tuple[str, ...]]]:
    pull = Pull(70, state, False, "abc", "bot/bump", "main", "", "clean", "bot", "NONE", cross_repository=fork)
    real, started = world_mod.World(1), []
    monkeypatch.setattr(real, "_hub", lambda main: SimpleNamespace(pull=lambda number: pull))
    monkeypatch.setattr(real, "_start_issue", lambda main, number, *args: started.append((str(number), *args)))
    return real, started


@pytest.mark.parametrize("state", ["open", "closed"])  # マージの後に落ちた続きは、片付けが残る
def test_PR_の番号に_pull_を付けて_ndf_run_を起動する(state: str, monkeypatch: pytest.MonkeyPatch) -> None:
    real, started = _world_with(monkeypatch, state, fork=False)
    real.launch_pull(MAIN, 70)
    assert started == [("70", "--pull")]


def test_フォークの_PR_は起動せず理由を返す(monkeypatch: pytest.MonkeyPatch) -> None:
    real, started = _world_with(monkeypatch, "open", fork=True)
    with pytest.raises(quickfix.Refused, match="フォーク"):
        real.launch_pull(MAIN, 70)
    assert started == []
