"""作り直した計画の 1 周目に、途中だった Issue を GitHub と Redmine から読んでキューの先頭へ入れ、失った実行の記録の続きを起動する（#8065）。"""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from ndf.core import durable_rebuild
from ndf.domains.queue import holds, person_holds, plan, rebuilt_world, run_progress, shape
from ndf.domains.queue import world as world_mod
from ndf.domains.run import lock, record, start_conditions
from ndf.domains.run.issues import DRAFTED_LABEL
from tickets_world import joined

from .test_queue_open_list import world_of
from .test_queue_plan import MAIN, Fake, _close, _quick_rest, answer  # noqa: F401 自動で使う fixture も持ち込む

CLOSED, NEW, HELD, PARKED, WAITING, LOCKED, DRAFTED, NAMED, OTHER = 1, 2, 3, 4, 5, 6, 7, 8, 9


class Hub:
    """開いている Issue と PR を返す偽の GitHub。`numbers` が None なら、Issue を読むと落ちる（Redmine のリポジトリ）。"""

    repo = "o/r"

    def __init__(self, branch: str, numbers: Any) -> None:
        self.branch, self.numbers = branch, numbers
        self.down = False

    def _row(self, number: int) -> dict[str, Any]:
        labels = [{"name": lock.running_label(lock.machine())}] if number in (LOCKED, CLOSED) else []
        labels += [{"name": start_conditions.LABEL}] if number == WAITING else []
        return {
            "number": number, "title": f"題 {number}", "body": "", "state": "closed" if number == CLOSED else "open", "labels": labels,
            "html_url": f"https://github.com/o/r/issues/{number}", "updated_at": "2027-01-02T00:00:00Z", "milestone": None,
            "user": {"login": "a", "id": 1}, "assignees": [], "state_reason": None, "author_association": "OWNER",
            "issue_dependencies_summary": {"blocked_by": 0, "total_blocked_by": 0}, "sub_issues_summary": {"total": 0, "completed": 0},
        }  # fmt: skip

    def pages(self, path: str, query: dict[str, Any]) -> list[dict[str, Any]]:
        if path.endswith("/pulls"):
            return [self._pull(n) for n in (CLOSED, HELD, PARKED, WAITING, DRAFTED)]
        assert self.numbers is not None, "Redmine のリポジトリで GitHub の Issue を読んだ"
        if self.down:
            raise OSError("GitHub に届かない")
        return [self._row(n) for n in self.numbers if n != CLOSED]

    def _pull(self, number: int) -> dict[str, Any]:
        drafted = number == DRAFTED  # 人の承認だけを待つ PR
        return {
            "number": 70 + number, "draft": drafted, "labels": [{"name": DRAFTED_LABEL}] if drafted else [],
            "head": {"ref": self.branch.format(number), "repo": {"full_name": "o/r"}}, "body": f"Issue: {number}\n",
        }  # fmt: skip

    def nodes(self, numbers: Any, kind: str, fields: str) -> dict[int, Any]:
        assert self.numbers is not None, "Redmine のリポジトリで GitHub の Issue を読んだ"
        if self.down:
            raise OSError("GitHub に届かない")
        return {
            n: {"state": "CLOSED" if n == CLOSED else "OPEN", "stateReason": None, "body": "", "labels": {"nodes": []}, "milestone": None}
            for n in numbers
        }


class Tracked(Fake):
    """Issue と PR を本物の口（`real`）で、偽の GitHub か Redmine から読む外の口。"""

    def __init__(self, real: world_mod.World, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.real = real

    def fresh_issues(self) -> None:
        self.real.fresh_issues()

    def unfinished(self, main: str, named: Any) -> Any:
        return self.real.unfinished(main, named)

    def in_scope(self, main: str, scope: Any) -> Any:
        return self.real.in_scope(main, scope)

    def hold_states(self, main: str, refs: Any) -> dict[Any, Any]:
        return {}


@pytest.fixture(params=["GitHub", "Redmine"])
def tracked(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """本物の口を持つ外の口を作る関数と、管理先に届かなくする関数と、メインディレクトリ。"""
    numbers = (CLOSED, NEW, HELD, PARKED, WAITING, LOCKED, DRAFTED, NAMED, OTHER)
    main = tmp_path / "main"
    if request.param == "GitHub":
        main.mkdir()
        hub = Hub("run/{}", numbers)
        cut = lambda on: setattr(hub, "down", on)  # noqa: E731
    else:
        subprocess.run(["git", "init", "-q", str(main)], check=True)
        w = joined(tmp_path, monkeypatch)
        for n in numbers:
            w.fake.add(n, subject=f"題 {n}", status=5 if n == CLOSED else 1)
        hub, route = Hub("feature/{}-x", None), w.fake.route

        def down(*_args: Any) -> Any:
            raise OSError("Redmine に届かない")

        cut = lambda on: setattr(w.fake, "route", down if on else route)  # noqa: E731
    real = world_of(monkeypatch, tmp_path, hub)  # type: ignore[arg-type]
    monkeypatch.setattr(real, "_git", lambda _main: SimpleNamespace(remote=lambda: "origin"))
    mine = SimpleNamespace(held_by=lambda who, plan_id: who == lock.machine(), step="merge")
    handed = SimpleNamespace(held_by=lambda *_: True, step=shape.HANDED)
    others = SimpleNamespace(held_by=lambda *_: False, step="merge")
    locks = {LOCKED: mine, CLOSED: mine, NEW: handed, OTHER: others}
    monkeypatch.setattr(rebuilt_world.owners, "read_owners", lambda *_: SimpleNamespace(locks=locks))
    return lambda *args, **kwargs: Tracked(real, *args, **kwargs), cut, str(main)


def _rebuilt(folder: Path, main: str) -> None:
    """人が決めたことだけを引き継いで、作り直すところ。"""
    folder.mkdir()
    entry = {**shape.new_entry(), shape.NAMED: [NAMED, CLOSED]}
    entry[shape.HOLDS] = [{"issue": HELD, "repo": "o/r", "number": OTHER, "until": holds.CLOSES}]
    plan.plan_decisions.save_decisions(folder, {**shape.initial(), "repos": {main: entry}})
    durable_rebuild.allow_fresh(record.database_url(folder))
    person_holds.add_holds(folder, main, [PARKED], record.now())


def _waiting() -> dict[int, dict[str, Any]]:
    return {WAITING: {"updated_at": "t", "body": "本文\n\n## 着手の条件\n\n- human: 実機で開く\n"}}


def test_途中だった_Issue_は判断が並べ替えてもキューの先頭に入り_閉じた_待たせた_保留した_条件を待つものは入らない(
    tmp_path: Path, tracked: Any
) -> None:
    make, _cut, main = tracked
    folder = tmp_path / "queue"
    _rebuilt(folder, main)
    world = make([answer(queue=[NEW, DRAFTED, LOCKED])], concurrency=0)
    world.waiting, world.closed = _waiting(), {CLOSED}
    entry = plan.turn(folder, world)["repos"][main]
    assert entry["queue"] == [LOCKED, DRAFTED, NEW, NAMED]
    listed = {i["number"] for i in world.real.materials(main, entry, {"reasons": [], "metrics": None}, [])["issues"]}
    assert NEW in listed and CLOSED not in listed  # 壊れている間に作られた Issue は候補に入り、閉じた Issue は入らない
    assert [h["issue"] for h in entry[shape.HOLDS]] == [HELD] and [w["issue"] for w in entry[shape.WAITS]] == [WAITING]
    world.concurrency, world.answers = 1, [answer(queue=[])]
    plan.turn(folder, world)
    assert [c for c in world.calls if c[0] == "launch"] == [("launch", LOCKED)]


def test_管理先に届かない間は_途中だった_Issue_を開いているとみなさず_届いたら入れる(tmp_path: Path, tracked: Any) -> None:
    make, cut, main = tracked
    folder = tmp_path / "queue"
    _rebuilt(folder, main)
    world = make([answer(queue=[])], concurrency=3)
    world.waiting = _waiting()
    cut(True)
    with pytest.raises(Exception, match="届かない"):
        world.unfinished(main, [NAMED])
    entry = {**shape.new_entry(), shape.REBUILT: True, "authors": "all", shape.NAMED: [NAMED]}
    plan.rebuilt_start.queue_unfinished(world, main, entry)
    assert (entry["queue"], entry[shape.REBUILT], entry[shape.NAMED]) == ([], True, [NAMED])
    cut(False)
    world.concurrency = 0
    assert plan.turn(folder, world)["repos"][main]["queue"] == [LOCKED, DRAFTED, NAMED]


def test_急ぎの_Issue_と人が並べ直したものは_途中だった_Issue_の先頭に譲らない() -> None:
    entry = {**shape.new_entry(), "queue": [4, 1, 2, 3], shape.INTERRUPTED: [2, 3, 9], shape.URGENT: [1]}
    plan.rebuilt_start.put_first(entry)
    assert (entry["queue"], entry[shape.INTERRUPTED]) == ([1, 2, 3, 4], [2, 3])
    entry["queue"], entry[shape.ORDER] = [1, 4, 3, 2], [4, 3]
    plan.rebuilt_start.put_first(entry)
    assert entry["queue"] == [1, 2, 4, 3]


def test_開いている_PR_が上限に達していても_もう_PR_のある途中だった_Issue_は始める(tmp_path: Path) -> None:
    world = Fake([answer(queue=[4])], concurrency=3)
    world.open_prs = {"limit": 1, "pulls": [{"pr": 75, "issue": 5}], "skipped": []}
    world.unfinished = lambda main, named: ([5], [])  # type: ignore[attr-defined]
    durable_rebuild.allow_fresh(record.database_url(tmp_path))
    plan.turn(tmp_path, world, [MAIN])
    assert [c for c in world.calls if c[0] == "launch"] == [("launch", 5)]


def test_実行の記録だけを失うと_計画が流している_Issue_を_判断に渡さず続きとして起動し_繰り返せば止まりにする(tmp_path: Path) -> None:
    world = Fake([answer(queue=[4]), answer()], concurrency=3)
    plan.turn(tmp_path, world, [MAIN])
    world.states[4] = ("stopped", None, run_progress.NO_RECORD)  # 本物は記録の無い Issue をこう読む
    world.calls.clear()
    for _ in range(2):
        assert plan.turn(tmp_path, world)["repos"][MAIN]["running"] == [4]
    assert world.calls == [("launch", 4)] * 2
    world.calls.clear()
    plan.turn(tmp_path, world)
    [(_judge, reasons)] = world.calls
    assert "#4 が止まった" in reasons[0]
