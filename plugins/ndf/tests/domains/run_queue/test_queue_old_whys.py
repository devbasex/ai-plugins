"""流してよい範囲の外にある理由のうち、廃止したキー（#7752）が残る計画を、範囲を読み直す前でも読める（#7816）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import admission, authors, instructions, observe, plan, shape, status
from ndf.domains.queue.scope import AUTHORS, INSIDE, OUTSIDE_WHY, SCOPE

from .test_queue_authors import Hub, Public, row
from .test_queue_plan import MAIN, MATERIAL

GONE = {"no_label": [4], "not_owner": [5], "changed": [6]}


def _entry(outside: dict[str, list[int]]) -> dict[str, Any]:
    label = {"kind": "label", "name": "now"}
    return {**shape.new_entry(), SCOPE: label, AUTHORS: "all", INSIDE: [1], "queue": [1, 4, 5, 6, 7], OUTSIDE_WHY: outside}


def _status(monkeypatch: pytest.MonkeyPatch, folder: Path, entry: dict[str, Any]) -> dict[str, Any]:
    state = {**shape.initial(), "repos": {str(folder): entry}}
    monkeypatch.setattr(status.plan, "last_cycle", lambda _folder: plan.Cycle("queue-cycle-1", "SUCCESS", 1, state))
    monkeypatch.setattr(status, "stopping_runs", lambda _main, _entry: 0)
    monkeypatch.setattr(status.places, "resolve", lambda kind, _main: folder / kind)  # `folder` は git のリポジトリでない
    return status.state_result("queue", folder, None)


def test_廃止した理由の_Issue_は理由の文なしで範囲の外と出て_今ある理由は文が付く(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    got = _status(monkeypatch, tmp_path, _entry({**GONE, "scope": [7]}))
    found = {i["name"]: i["reason"] for i in got["items"] if i["result"] == "queued"}
    assert found["#1"] is None
    assert all(found[name].startswith("流してよい範囲の外なので") for name in ("#4", "#5", "#6"))
    assert f"流してよい範囲の外（{authors.WHYS['scope']}）" in found["#7"]
    assert f"流さない Issue が 4 件ある（{authors.WHYS['scope']}: 1 件）" in got["summary"]


def test_廃止した理由だけなら_要約は件数だけを出す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    summary = _status(monkeypatch, tmp_path, _entry(GONE))["summary"]
    assert "流さない Issue が 3 件ある" in summary and "3 件ある（" not in summary


def test_廃止した理由が残っても_質問と承認待ちの一覧は欠けない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    waits = [{"issue": 9, "question": "承認するか", "approval": MATERIAL}]
    entry = {**_entry(GONE), "asks": [{"issue": 8, "question": "問う"}], shape.APPROVALS: waits}
    asking = {i["name"]: i for i in _status(monkeypatch, tmp_path, entry)["items"] if i["result"] == "asking"}
    assert {name: i["reason"] for name, i in asking.items()} == {"#8": "問う", "#9": "承認するか"}
    assert asking["#9"]["approval"]["what"] == MATERIAL["what"]


def test_廃止した理由が残っても_確かめを待たせる処理と人の指示の読み取りは失敗しない() -> None:
    entry = {**_entry(GONE), shape.ADMISSION: []}
    assert admission.admit_chosen(Public([], Hub([])), MAIN, entry, [1], [], []) == [1]
    said = {"at": "2026-12-14T01:00:00Z", "text": "先に流す"}
    instructions.take_bodies(entry, [{"number": 1, "said": said}])
    assert [r["issue"] for r in entry[instructions.INSTRUCTED]] == [1]


def test_範囲を読んだら_廃止した理由は計画から無くなる() -> None:
    entry = _entry(GONE)
    observe.read_scope(Public([], Hub([row(1, "writer", "MEMBER", ("now",)), row(4, "writer", "MEMBER")])), MAIN, entry)
    assert (entry[INSIDE], entry[OUTSIDE_WHY]) == ([1], {"scope": [4]})
