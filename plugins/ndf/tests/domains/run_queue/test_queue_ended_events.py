"""流し終えた Issue を、計画の状態ごとにどの事象として足すか（`events.note_ended`）の現状固定テスト（#7672）。"""

from __future__ import annotations

from typing import Any

import pytest
from ndf.domains.queue import events
from ndf.domains.queue.shape import APPROVALS, CONTINUES, CUT, FACTS, KNOWN, OUTAGE, PERSON_HOLDS, VERIFYING, WAITS, initial, new_entry

from .test_queue_plan import MAIN

STOPPED = {"issue": 1, "reason": "落ちた"}


def _ended(entry: dict[str, Any], pulls: tuple[int, ...] = (), **over: Any) -> list[tuple[Any, ...]]:
    """#1 を流し終えた周に足された事象の、種類・名前・理由・PR の番号か。"""
    state = {**initial(), "repos": {MAIN: {**new_entry(), **entry}}, **over}
    events.note_ended(state, MAIN, [1], pulls)
    return [(e["kind"], e["name"], e["reason"], events.PULL in e) for e in events.events_of(state)]


@pytest.mark.parametrize(
    ("entry", "told"),
    [
        ({}, ("done", None)),
        ({"stuck": [STOPPED]}, ("stuck", "落ちた")),
        ({VERIFYING: [STOPPED]}, ("verifying", "落ちた")),
        ({CONTINUES: [STOPPED]}, ("continues", "落ちた")),
        ({"stuck": [STOPPED], VERIFYING: [{**STOPPED, "reason": "別"}]}, ("stuck", "落ちた")),
        ({"stuck": [STOPPED], WAITS: [{"issue": 1}]}, ("stuck", "落ちた")),  # 条件を待つ Issue でも、止まりは知らせる
        ({"stuck": [STOPPED], CUT: [1]}, ("stuck", "落ちた")),  # 接続が切れていなければ、切れの記録は見ない
    ],
)
def test_現状固定_流し終えた_Issue_を種類と理由に分けて足す(entry: dict[str, Any], told: tuple[str, Any]) -> None:
    kind, reason = told
    assert _ended(entry) == [(kind, "#1", reason, False)]


@pytest.mark.parametrize(
    "entry",
    [
        {"running": [1]},
        {"queue": [1]},
        {APPROVALS: [{"issue": 1}]},
        {"stuck": [{**STOPPED, KNOWN: True}]},
        {WAITS: [{"issue": 1}]},
        {PERSON_HOLDS: [{"issue": 1}]},
        {VERIFYING: [STOPPED], "queue": [1]},
    ],
)
def test_現状固定_ほかで知らせるか終わっていない_Issue_は足さない(entry: dict[str, Any]) -> None:
    assert _ended(entry) == []


def test_現状固定_接続が切れている間は_切れで止まった止まりだけを足さない() -> None:
    lost = {OUTAGE: {"places": []}}
    assert _ended({"stuck": [STOPPED], CUT: [1]}, **lost) == []
    assert _ended({VERIFYING: [STOPPED], CUT: [1]}, **lost) == [("verifying", "#1", "落ちた", False)]


def test_現状固定_計画で流す_PR_は番号が_PR_であることを残す() -> None:
    assert _ended({}, pulls=(1,)) == [("done", "#1", None, True)]


def test_現状固定_題の分かる_Issue_だけ_事象に題を添える() -> None:
    state = {**initial(), "repos": {MAIN: {**new_entry(), FACTS: [{"issue": 1, "title": "直す"}]}}}
    events.note_ended(state, MAIN, [1, 2])
    assert [(e["name"], e.get("title")) for e in events.events_of(state)] == [("#1", "直す"), ("#2", None)]


def test_現状固定_続きの項目が無い前の形の計画にも足せる() -> None:
    entry = {k: v for k, v in new_entry().items() if k != CONTINUES}
    state = {**initial(), "repos": {MAIN: entry}}
    events.note_ended(state, MAIN, [1])
    assert (events.events_of(state)[0]["kind"], entry[CONTINUES]) == ("done", [])
