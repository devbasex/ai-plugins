"""同じ `decide:` の行を 2 つの計画が別々に人へ聞かず、一方に届いた回答をもう一方の会話へ知らせる（#7853）。

保存先は bare のリポジトリで、2 つの計画はそれぞれの clone で表す。Issue の本文は 2 つの計画が共有する。"""

from __future__ import annotations

from collections.abc import Collection
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import git_sandbox
import pytest
from ndf.contracts import limits
from ndf.core import places
from ndf.domains.ask import files, store
from ndf.domains.queue import ask_overlap, decisions, events, issue_rows, observe, replies, shape, shared_asks
from ndf.domains.run import lock, ref_notes

from .test_queue_ask_draft import Tracker
from .test_queue_decisions import World as DecisionWorld
from .test_queue_decisions import _cycle

T0 = datetime(2026, 12, 31, tzinfo=timezone.utc)
LEASE = timedelta(seconds=limits.seconds(lock.LIMIT))
ROW = "decide: 設計の承認: https://github.com/o/r/pull/7"
BODY = f"本文\n\n## 着手の条件\n\n- {ROW}\n"
NOTE = "直す所は 3 つ。表の列を減らす。\n章を分ける。例を足す"


class World(DecisionWorld):
    """共有の記録に本物の git ref を使う外の口。`now` は計画の時計。"""

    def __init__(self, issues: Tracker) -> None:
        super().__init__(BODY)
        self.issues, self.now = issues, T0
        self.claim_asks = self._claim
        self.written_answer = lambda main, number, condition: ask_overlap.answer_in(self.issues.body(number), condition)

    def _claim(self, main: str, keys: Collection[decisions.Key]) -> dict[decisions.Key, str]:
        return shared_asks.claim_asks(Path(main), keys, self.now)

    def settled_reason(self, main: str, question: dict[str, Any]) -> Optional[str]:  # noqa: F811
        number = question["decide"]["issue"]
        return ask_overlap.settled_reason(question, self.issues.is_closed(number), self.issues.body(number))


class Plan:
    """clone 1 つの計画。"""

    def __init__(self, repo: Path, issues: Tracker) -> None:
        self.main, self.world = repo, World(issues)
        self.entry: dict[str, Any] = {**shape.new_entry(), "authors": "all"}

    def cycle(self, after: timedelta = timedelta(0)) -> None:
        self.world.now = T0 + after
        _cycle(self.world, self.main, self.entry)
        observe.drop_settled(self.world, str(self.main), self.entry)  # type: ignore[arg-type]

    def questions(self, state: str) -> list[dict[str, Any]]:
        return [q for q in decisions._all_questions(str(self.main)) if q["state"] == state]

    def answer(self, option: str, note: Optional[str], by: str = "オーナー") -> None:
        (asked,) = self.questions(files.WAITING)
        store.settle(places.prepare("ndf-ask", self.main), asked["id"], files.ANSWERED, {"option": option, "note": note, "by": by})

    def told(self) -> list[dict[str, Any]]:
        """この周に会話へ知らせた、ほかの計画に届いた回答。"""
        state = {**shape.initial(), "repos": {str(self.main): self.entry}}
        replies._note_elsewhere(state, str(self.main), self.entry)
        return [e[replies.KEY] for e in events.events_of(state)]


@pytest.fixture
def plans(tmp_path: Path) -> tuple[Plan, Plan]:
    git_sandbox.sh(tmp_path, "init", "-q", "--bare", "origin.git")
    issues = Tracker(BODY)
    for name in ("one", "two"):
        git_sandbox.sh(tmp_path, "clone", "-q", "origin.git", name)
    return Plan(tmp_path / "one", issues), Plan(tmp_path / "two", issues)


def test_先に聞いた計画があれば_後の計画は聞かずに回答を待つ(plans: tuple[Plan, Plan]) -> None:
    one, two = plans
    one.cycle()
    two.cycle()
    assert len(one.questions(files.WAITING)) == 1 and two.questions(files.WAITING) == []
    (row,) = issue_rows.held_rows(two.entry, decisions.asked(str(two.main)))
    assert f"{lock.machine()} の計画が人へ聞いている" in str(row[2])


def test_待っていた計画は_聞いた計画に届いた回答の全文を_1_回だけ会話へ知らせる(plans: tuple[Plan, Plan]) -> None:
    one, two = plans
    one.cycle()
    two.cycle()
    one.answer(decisions.CHANGE, NOTE)
    one.cycle()
    two.cycle()
    (told,) = two.told()
    assert (told["option"], told["note"], told["by"]) == (decisions.CHANGE, " ".join(NOTE.split()), "オーナー")
    two.cycle()
    assert two.told() == [] and two.questions(files.WAITING) == [] and one.told() == []


def test_聞いた計画が止まれば_期限の後にもう一方が聞き直し_戻った計画の質問は取り下げる(plans: tuple[Plan, Plan]) -> None:
    one, two = plans
    one.cycle()
    two.cycle(LEASE - timedelta(seconds=1))
    assert two.questions(files.WAITING) == []
    two.cycle(LEASE)
    assert len(two.questions(files.WAITING)) == 1
    one.cycle(LEASE + timedelta(seconds=1))
    assert one.questions(files.WAITING) == [] and len(one.questions(files.RETRACTED)) == 1


def test_聞いている計画が動いていれば_最初の期限を過ぎても_もう一方は聞かない(plans: tuple[Plan, Plan]) -> None:
    one, two = plans
    one.cycle()
    one.cycle(LEASE * 0.6)
    two.cycle(LEASE * 1.5)
    assert two.questions(files.WAITING) == [] and len(one.questions(files.WAITING)) == 1


def test_両方が聞いていても_一方の回答が写れば_もう一方の質問を_回答の全文を理由に取り下げる(plans: tuple[Plan, Plan]) -> None:
    one, two = plans
    one.world.claim_asks = two.world.claim_asks = lambda main, keys: {}  # 記録を持たないバージョンの計画が混ざった
    one.cycle()
    two.cycle()
    one.answer(decisions.CHANGE, NOTE)
    one.cycle()
    two.cycle()
    (dropped,) = two.questions(files.RETRACTED)
    assert " ".join(NOTE.split()) in dropped["retracted"]["reason"]  # `ndf ask wait` が出す理由
    assert [t["note"] for t in two.told()] == [" ".join(NOTE.split())]


def test_両方に回答が届いたら_後から写した計画の会話へ_先の回答の全文も知らせる(plans: tuple[Plan, Plan]) -> None:
    one, two = plans
    one.world.claim_asks = two.world.claim_asks = lambda main, keys: {}
    one.cycle()
    two.cycle()
    one.answer(decisions.CHANGE, NOTE)
    two.answer(decisions.CHANGE, "前の回答を見る")
    one.cycle()
    two.cycle()
    assert [t["note"] for t in two.told()] == [" ".join(NOTE.split())]


def test_判断の_AI_が先に出した承認の質問も_ほかの計画が聞いていれば消す(plans: tuple[Plan, Plan]) -> None:
    one, two = plans
    one.cycle()
    two.entry["asks"] = [{"issue": 123, "why": "approval", "question": "設計を承認するか"}]
    two.cycle()
    assert two.entry["asks"] == [] and two.questions(files.WAITING) == []


def test_記録を読み書きできなければ_聞かずに_次の周で聞く(plans: tuple[Plan, Plan]) -> None:
    one, _ = plans

    def broken(_main: str, _keys: Collection[decisions.Key]) -> dict[decisions.Key, str]:
        raise ref_notes.NoteError("接続できない")

    works, one.world.claim_asks = one.world.claim_asks, broken
    one.cycle()
    assert one.questions(files.WAITING) == []
    one.world.claim_asks = works
    one.cycle()
    assert len(one.questions(files.WAITING)) == 1


def test_前の回の回答は_聞き直している行の回答と読まない() -> None:
    old = f"{BODY}\n## 進行\n\n- 変更要求: {ROW}（オーナー・2026-12-30T00:00:00+00:00） 古い直し\n"
    assert ask_overlap.answer_in(old, ROW) is None
