"""条件が揃ってキューに入った後に本文へ着手の条件が足された Issue を、始める直前に読んで条件待ちへ戻す（#7093）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from ndf.core import issue_body
from ndf.domains.queue import plan, shape, start_waits
from ndf.domains.queue import world as world_mod
from ndf.domains.run import record

from .test_queue_plan import MAIN, Fake, _quick_rest, answer  # noqa: F401 周の休みを短くする
from .test_queue_verifications import Issues

HEAD = "本文\n\n## 着手の条件\n\n"


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


class Queued(Fake):
    """本物と同じく、条件待ちのラベルを付けた Issue は次の周の条件待ちの一覧に載る。`bodies` はキューの Issue の本文。"""

    unreadable = False

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.bodies: dict[int, str] = {}
        self.queued_rows = self._read_queued

    def _read_queued(self, main: str, numbers: Any) -> list[dict[str, Any]]:
        if self.unreadable:
            raise RuntimeError("GitHub に届かない")
        return [{"number": n, "updated_at": None, "body": self.bodies[n]} for n in numbers if n in self.bodies]

    def wait_added(self, main: str, number: int) -> dict[str, Any]:
        self.calls.append(("wait_added", number))
        self.waiting[number] = {"updated_at": "t9", "body": self.bodies[number]}
        return {"number": number, "updated_at": None, "body": self.bodies[number]}

    def started(self) -> list[int]:
        return [c[1] for c in self.calls if c[0] == "launch"]


def test_条件が揃ってキューに入った後に_after_が足された_Issue_は_始まらず条件待ちに戻り_閉じたら始まる(tmp_path: Path) -> None:
    """2026-12-23 の順（nd-factory#2088）: #2087 が閉じてキューに入る → `after: #2129` が足される（ラベルは付かない）→ 順が来る。"""
    world = Queued([answer(queue=[2088]), *(answer() for _ in range(8))], concurrency=0)
    world.waiting[2088] = {"updated_at": "t1", "body": f"{HEAD}- after: #2087\n"}
    plan.turn(tmp_path, world, [MAIN])
    world.closed_refs.add((None, 2087))
    world.lines += 1200  # 空きが無い周を、変更の量の判断で終える
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert (entry["queue"], entry[shape.WAITS], world.waiting) == ([2088], [], {})  # ラベルが外れてキューにある
    world.bodies[2088] = f"{HEAD}- after: #2087\n- after: #2129\n"
    world.concurrency = 1
    plan.turn(tmp_path, world)  # 順が来た
    assert world.started() == [] and ("wait_added", 2088) in world.calls
    world.lines += 1200
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert (entry["queue"], shape.waiting_issues(entry), entry["stuck"], world.started()) == ([], {2088}, [], [])
    world.closed_refs.add((None, 2129))
    assert plan.turn(tmp_path, world)["repos"][MAIN]["running"] == [2088]


@pytest.mark.parametrize(
    "line",
    ["- after: #3", "- count: `is:closed` >= 2", "- [ ] human: 実機で見る", "- decide: どちらにするか"],
    ids=lambda x: x.split(":")[0],
)
def test_揃っていない条件のある_Issue_は始めず_空いたスロットで次の_Issue_を始める(tmp_path: Path, line: str) -> None:
    world = Queued([answer(queue=[5, 6])], concurrency=1)
    world.bodies = {5: f"{HEAD}{line}\n", 6: "条件の無い本文"}
    plan.turn(tmp_path, world, [MAIN])
    assert (world.started(), list(world.waiting)) == ([6], [5])


def test_条件が揃っている_Issue_と_マージ後の確かめだけが残る_Issue_は始める(tmp_path: Path) -> None:
    world = Queued([answer(queue=[5, 6])], concurrency=2)
    world.closed_refs.add((None, 3))
    world.counts["is:closed"] = 2
    world.bodies = {
        5: f"{HEAD}- after: #3\n- count: `is:closed` >= 2\n- [x] human: 実機で見る\n- [x] decide: どちらにするか\n",
        6: f"{HEAD}- check: ci: 画面に出る\n",
    }
    plan.turn(tmp_path, world, [MAIN])
    assert (world.started(), world.waiting) == ([5, 6], {})


def test_本文を読めなければ_揃ってキューに入ったものとして始める(tmp_path: Path) -> None:
    world = Queued([answer(queue=[5])], concurrency=1)
    world.unreadable = True
    plan.turn(tmp_path, world, [MAIN])
    assert world.started() == [5]


def test_進行で済んだ人の作業の行にはチェックが付き_始める直前に待ちへ戻さない(monkeypatch: pytest.MonkeyPatch) -> None:
    body = f"{HEAD}- human: 実機で見る\n- human: 実機で見る（後から足した行）\n\n## 進行\n\n実機で通った\n"
    issues = Issues(body)
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_issues", lambda _main: issues)
    world.tick_human(MAIN, 123, ["human: 実機で見る"])
    after = issues.bodies[123]
    assert issue_body.blocking_start(after) == ["human: 実機で見る（後から足した行）"]
    assert f"- [x] human: 実機で見る（{start_waits.TICKED}）" in after and after.endswith("## 進行\n\n実機で通った\n")
