"""設計の承認と要求の承認を取り直す理由（質問の `decide` の `reask`。#7774）。"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any, Optional

import pytest

from ndf import contracts
from ndf.core import places
from ndf.domains.ask import intake, store
from ndf.domains.queue import decisions
from ndf.domains.run import requirement_gate

LINK = "https://github.com/o/r/issues/123"
DESIGN = "decide: 設計の承認: https://github.com/o/r/pull/12"
REMADE = DESIGN.replace("/12", "/13")
REQUIREMENT = "decide: 要求の承認"
AGAIN = f"{REQUIREMENT}: 2 回目"


@pytest.fixture
def main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    return str(tmp_path)


def _ask(main: str, condition: str, body: str = "本文", head: str = "a" * 40) -> dict[str, Any]:
    """本文 `body` の Issue の、`condition` の質問を出し、残した質問を返す。"""
    text = f"{body}\n\n## 着手の条件\n\n- {condition}\n"
    return _keep(main, condition, text, head)


def _keep(main: str, condition: str, text: str, head: str = "a" * 40) -> dict[str, Any]:
    pull = decisions.design_url(condition, LINK)
    design = None if pull is None else decisions.Design(pull, "設計", "", head, ())
    question = decisions.decision_question(main, 123, LINK, condition, decisions.Facts("絞り込み", text, design=design))
    folder = places.prepare("ndf-ask", Path(main))
    kept = store.question_of(folder, decisions.keep_decision(main, question, text))
    assert kept is not None and contracts.schema_errors(kept, "schemas/ask.schema.json") == []
    return kept


def _answer(main: str, question: dict[str, Any], option: str, note: Optional[str] = None) -> None:
    store.settle(places.resolve("ndf-ask", Path(main)), question["id"], store.ANSWERED, {"option": option, "note": note, "by": "オーナー"})


@pytest.mark.parametrize("condition", [DESIGN, REQUIREMENT], ids=["設計", "要求"])
def test_初めてのリクエストには理由が入らない(main: str, condition: str) -> None:
    assert "reask" not in _ask(main, condition)["decide"]


@pytest.mark.parametrize(("first", "second"), [(DESIGN, REMADE), (REQUIREMENT, AGAIN)], ids=["設計", "要求"])
def test_変更要求の後の取り直しは_回答と直す所が分かる(main: str, first: str, second: str) -> None:
    _answer(main, _ask(main, first), decisions.CHANGE, "件数を足す")
    assert "「変更要求」だった（件数を足す）" in _ask(main, second)["decide"]["reask"]


def test_設計の_PR_が作り直されると_承認済みだったことと_PR_の変化が分かる(main: str) -> None:
    _answer(main, _ask(main, DESIGN), decisions.APPROVE)
    reask = _ask(main, REMADE, head="b" * 40)["decide"]["reask"]
    assert "設計の承認は、承認済みだった" in reask and "pull/12 から https://github.com/o/r/pull/13 に変わった" in reask


def test_承認の後に要求の意味が変わると_変わったことが分かる(main: str) -> None:
    _answer(main, _ask(main, REQUIREMENT), decisions.APPROVE)
    material = f"{requirement_gate.HEADING}\n\n- {requirement_gate.PURPOSE}: 絞る\n- {requirement_gate.CHANGED}: 100 件が 50 件になった\n"
    reask = _ask(main, AGAIN, material)["decide"]["reask"]
    assert "要求の承認は、承認済みだった" in reask and "100 件が 50 件になった" in reask


@pytest.mark.parametrize("condition", [DESIGN, REQUIREMENT], ids=["設計", "要求"])
def test_決まらないまま取り下げた質問を出し直すと_取り下げた理由が分かる(main: str, condition: str) -> None:
    decisions.retract_decision(main, _ask(main, condition)["id"], "文を直す")
    assert "承認されないまま取り下げた（文を直す）" in _ask(main, condition)["decide"]["reask"]


def test_前の質問がこのマシンに無くても_本文の前の回の回答から分かる(main: str) -> None:
    body = f"本文\n\n## 着手の条件\n\n- [x] {REQUIREMENT}（変更要求: オーナー・t）\n- {AGAIN}\n"
    assert "変更要求: オーナー" in _keep(main, AGAIN, body)["decide"]["reask"]


def test_人へ出る前に取り下げた質問と_別の承認の質問は_前のリクエストに数えない(main: str, monkeypatch: pytest.MonkeyPatch) -> None:
    _answer(main, _ask(main, REQUIREMENT), decisions.APPROVE)
    monkeypatch.setattr(intake, "entry", lambda _env, issue, gate: {"state": "held", "issue": issue, "gate": gate})
    held = _ask(main, DESIGN)
    assert "reask" not in held["decide"]  # 要求の承認は、設計の承認の前のリクエストではない
    decisions.retract_decision(main, held["id"], "受け付けで直す")
    assert "reask" not in _ask(main, DESIGN)["decide"]


def test_同じ_Issue_の別の設計の承認が決まっていなければ_取り直しと数えない(main: str) -> None:
    body = f"本文\n\n## 着手の条件\n\n- {DESIGN}\n- {REMADE}\n"
    _keep(main, DESIGN, body)
    assert "reask" not in _keep(main, REMADE, body)["decide"]
