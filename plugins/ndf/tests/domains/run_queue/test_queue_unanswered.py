"""人に出した質問は、判断の AI が返し直さなくても、回答を受けるまで計画の `asks` に残る（#8041）。"""

from __future__ import annotations

from typing import Any, Optional

import pytest
from ndf.domains.queue import instructions, notices, settle, shape

from .test_queue_plan import MAIN, Fake, answer

QUESTION = {"issue": 5, "question": "設計を承認するか", "why": "approval"}
HANDING = {**QUESTION, shape.HANDING_OVER: True}
WAIT = {"issue": 5, "unmet": ["decide: 設計の承認"], "human": []}


def _entry(**over: Any) -> dict[str, Any]:
    return {**shape.new_entry(), "authors": "all", "asks": [dict(QUESTION)], **over}


def _wish(text: str, said_by: Optional[str], typed_by: str) -> dict[str, Any]:
    return {"text": text, instructions.SAID_BY: said_by, instructions.TYPED_BY: typed_by}


def _settle(entry: dict[str, Any], *wishes: dict[str, Any], **over: Any) -> list[dict[str, Any]]:
    settle.settle_answer(Fake([]), MAIN, entry, {"answer": answer(**over)}, wishes)
    return entry["asks"]


def test_判断が質問を返さなくても_未回答の質問が残り_同じ知らせをもう一度出さない() -> None:
    world, entry = Fake([]), _entry()
    state = {**shape.initial(), "repos": {MAIN: entry}}
    notices.notify_people(world, state, None)
    assert _settle(entry, queue=[1]) == [QUESTION]
    notices.notify_people(world, state, None)
    assert len(world.notices) == 1
    assert (entry["queue"], [a["issue"] for a in shape.open_asks(entry)]) == ([1], [5])


@pytest.mark.parametrize(
    ("said_by", "typed_by", "left"),
    [
        (instructions.PERSON, instructions.PERSON, []),
        (None, instructions.PERSON, []),  # AI の会話の外で、人がフラグ無しで打った
        (instructions.ORGANIZER, instructions.ORGANIZER, [QUESTION]),
        (None, instructions.ORGANIZER, [QUESTION]),
    ],
)
def test_人の要望が番号を挙げて回答したときだけ_質問が外れる(said_by: Optional[str], typed_by: str, left: list[Any]) -> None:
    assert _settle(_entry(), _wish("#5 は A 案で進める", said_by, typed_by)) == left


def test_人の要望が別の番号を挙げても_質問は残る() -> None:
    assert _settle(_entry(), _wish("#50 は A 案で進める", instructions.PERSON, instructions.PERSON)) == [QUESTION]


@pytest.mark.parametrize("asked", [QUESTION, HANDING], ids=["ふつうの質問", "引き継ぐ途中"])
@pytest.mark.parametrize(
    ("plan", "judged"),
    [
        ({}, {"close": [{"issue": 5, "why": "done", "evidence": "済み"}]}),
        ({}, {"queue": [5]}),
        ({"running": [5]}, {}),
        ({shape.PERSON_HOLDS: [{"issue": 5, "at": None, "queued": False}]}, {}),
        ({shape.PERSON_HOLDS: [{"issue": 5, "at": None, "queued": False}]}, {"ask": [QUESTION]}),
    ],
    ids=["閉じた", "流す", "流している", "保留した", "保留した Issue をまた質問した"],
)
def test_閉じた_流す_人が保留した_Issue_の質問は外れる(asked: dict[str, Any], plan: dict[str, Any], judged: dict[str, Any]) -> None:
    assert _settle(_entry(asks=[dict(asked)], **plan), **judged) == []


@pytest.mark.parametrize(("asked", "left"), [(QUESTION, []), (HANDING, [HANDING])], ids=["ふつうの質問", "引き継ぐ途中"])
def test_着手の条件の待ちに入ると質問が外れ_引き継ぐ途中の質問だけは残る(asked: dict[str, Any], left: list[Any]) -> None:
    assert _settle(_entry(asks=[dict(asked)], **{shape.WAITS: [WAIT]})) == left


@pytest.mark.parametrize("asked", [QUESTION, HANDING], ids=["ふつうの質問", "引き継ぐ途中"])
def test_同じ_Issue_の新しい質問を返したら_新しいほう_1_件だけになる(asked: dict[str, Any]) -> None:
    new = {**QUESTION, "question": "直した設計を承認するか"}
    assert _settle(_entry(asks=[dict(asked)]), ask=[new]) == [new]


def test_依存先を待つ_Issue_は_判断が流すと選んでも質問が残り_依存先が閉じても回答まで流さない() -> None:
    entry = _entry(blocked=[5])
    world = Fake([])
    world.waiting_for = {5: [{"number": 6}]}
    settle.settle_answer(world, MAIN, entry, {"answer": answer(queue=[5])}, [])
    assert (entry["asks"], entry["queue"], entry[shape.UNBLOCK]) == ([QUESTION], [], [])
