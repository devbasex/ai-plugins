"""人が名指しして流した範囲の外の Issue は、人の承認か回答を待った後も名指しし直さずに続きが始まる。流さないと決めたか閉じた Issue には
指定を残さない。範囲の外なので始まらない待機の Issue は、`--status` の `reason` に理由を出す（#7613）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import authors, plan, shape, status
from ndf.domains.queue.scope import INSIDE, NAMED, OUTSIDE_WHY, SCOPE
from ndf.domains.run import claims, record

from .test_queue_authors import Hub, Public, row
from .test_queue_holds import _send
from .test_queue_plan import MAIN, _turn_with_wish, answer

LABEL = {"kind": "label", "name": "go"}
REQUIREMENT = "decide: 要求の承認"
CLOSE = {"issue": 4, "why": "not_planned", "evidence": "要望がやらないと求めた"}


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


class Waiting(Public):
    """流している間に足された `decide:` の行 `decide` を待つ外の口。"""

    decide = REQUIREMENT

    def wait_added(self, main: str, number: int) -> dict[str, Any]:
        body = f"本文\n\n## 着手の条件\n\n- {self.decide}\n"
        self.waiting[number] = {"updated_at": "t1", "body": body}
        return {"number": number, "updated_at": None, "body": body}

    def ask_decision(self, *_args: Any) -> None:
        """質問を人へ出したことにする。"""


def _waiting(tmp_path: Path, decide: str, *later: dict[str, Any]) -> Waiting:
    """範囲の外の #4 を名指しして流し、`decide` の行で止まって判断が 1 回済んだ周まで流す。その後の判断は `later` を返す。"""
    answers = [answer(), answer(), *later, *(answer() for _ in range(4))]  # 「流す」とだけ頼む要望は、判断の AI を呼ばずに反映される
    world = Waiting(answers, Hub([row(4, "outsider", "NONE")]))
    world.decide = decide
    plan.turn(tmp_path, world, [MAIN])
    _turn_with_wish(tmp_path, world, "#4 を流す")
    assert world.launched() == [4]
    world.states[4] = ("stopped", "criteria", f"{claims.ADDED_WAITS}: {decide}")
    entry = _judged(tmp_path, world)
    assert (shape.waiting_issues(entry), entry["running"]) == ({4}, [])
    return world


def _judged(tmp_path: Path, world: Waiting) -> dict[str, Any]:
    """変更の量で判断を回して周を終える。"""
    world.lines += 1200
    before = sum(c[0] == "judge" for c in world.calls)
    entry: dict[str, Any] = plan.turn(tmp_path, world)["repos"][MAIN]
    assert sum(c[0] == "judge" for c in world.calls) > before
    return entry


@pytest.mark.parametrize("decide", [REQUIREMENT, "decide: 設計の承認: https://github.com/o/r/pull/12", "decide: 保存の形をどちらにするか"])
def test_名指しして流した範囲の外の_Issue_は_人の回答を待つ間に判断が回っても_回答の後に続きが始まる(tmp_path: Path, decide: str) -> None:
    world = _waiting(tmp_path, decide)
    world.waiting[4] = {"updated_at": "t2", "body": f"本文\n\n## 着手の条件\n\n- [x] {decide}\n"}
    world.states[4] = ("running", None, None)
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert (world.launched(), entry["running"]) == ([4, 4], [4])


@pytest.mark.parametrize(
    "given_up", [{"drop": [{"issue": 4, "why": "要望がやらないと求めた"}]}, {"close": [CLOSE]}], ids=["外す", "閉じる"]
)
def test_人の回答を待つ_Issue_を流さないと決めたら_名指しの指定を残さない(tmp_path: Path, given_up: dict[str, Any]) -> None:
    world = _waiting(tmp_path, REQUIREMENT, answer(**given_up))
    _send(tmp_path, "#4 はやらない")
    assert plan.turn(tmp_path, world)["repos"][MAIN][NAMED] == []


def test_人の回答を待つ_Issue_を人が閉じたら_次の判断で名指しの指定が消える(tmp_path: Path) -> None:
    world = _waiting(tmp_path, REQUIREMENT)
    world.waiting.clear()  # 閉じた Issue は条件待ちの一覧に載らない
    world.closed.add(4)
    world.states[4] = ("closed", None, None)
    assert _judged(tmp_path, world)[NAMED] == []


def test_範囲の外なので始まらない待機の_Issue_は_status_の_reason_に範囲の外と書かれ_始まる_Issue_には書かれない(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry = {**shape.new_entry(), SCOPE: LABEL, INSIDE: [1], NAMED: [2], "queue": [1, 2, 4, 5], OUTSIDE_WHY: {"scope": [4]}}
    state = {**shape.initial(), "repos": {str(tmp_path): entry}}
    monkeypatch.setattr(status.plan, "last_cycle", lambda _folder: plan.Cycle("queue-cycle-1", "SUCCESS", 1, state))
    monkeypatch.setattr(status, "stopping_runs", lambda _main, _entry: 0)
    monkeypatch.setattr(status.places, "resolve", lambda kind, _main: tmp_path / kind)  # `tmp_path` は git のリポジトリでない
    found = {i["name"]: i["reason"] for i in status.state_result("queue", tmp_path, None)["items"] if i["result"] == "queued"}
    assert found["#1"] is None and found["#2"] is None
    assert "流してよい範囲の外" in found["#4"] and authors.WHYS["scope"] in found["#4"]
    assert "流してよい範囲の外" in found["#5"]  # 外にある理由をまだ読めていなくても出す
