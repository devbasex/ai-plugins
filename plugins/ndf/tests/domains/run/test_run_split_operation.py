"""コードと操作が混ざる Issue を、コードの Issue と運用の Issue に分ける（#7176）。

トグル `operation.HANDS_OVER` をオンにして確かめる。Issue の操作は本物の `GitHubIssues` を通し、GitHub だけをメモリの上の偽物にする。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from ndf import contracts
from ndf.domains.run import flow, operation, split, start_conditions, steps

from .test_run import drive
from .test_run_split import BuiltSplits, _answer, _code, _limit
from .test_run_split_waiters import FIRST, LAST, Splits, _waiting

STEPS = "## 期待する結果\n\n- [ ] 公開される\n\n## 手順\n\n- [ ] AI: 掲載の文を書く\n- [ ] 人: 送信する\n  - 理由: 本人の認証が必要\n"
OPERATION = {"title": "ストアへ登録する", "body": STEPS}
RULE = "マージ後に残る確かめに使う"


@pytest.fixture
def on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(operation, "HANDS_OVER", True)


@pytest.fixture
def off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(operation, "HANDS_OVER", False)


@pytest.fixture
def outside(repo: Path) -> Splits:
    return Splits(repo)


def _labels(outside: Splits, number: int) -> list[str]:
    return list(outside.hub.rows["o/r", number]["labels"])


@pytest.mark.usefixtures("on")
def test_目安に収まっても_操作だけの残りをラベルを付けて起票し_コードの_Issue_を_after_で待たせる(repo: Path, outside: Splits) -> None:
    outside.split_answer = {**_answer(_code(1)), "operation": OPERATION}
    outside.hub.add(20, _waiting("- after: #7"))
    data = drive(repo, outside)
    assert data["status"] == "done", data["reason"]
    made = outside.hub.rows["o/r", FIRST]
    assert (made["title"], ("o/r", LAST) in outside.hub.rows) == ("ストアへ登録する", False)
    assert _labels(outside, FIRST) == [operation.LABEL, start_conditions.LABEL]
    assert outside.hub.afters(FIRST) == ["after: #7"]
    assert [step.who for step in operation.steps_of(made["body"])] == [operation.AI, operation.HUMAN]
    assert outside.hub.afters(20) == ["after: #7", f"after: #{FIRST}"]  # 元の Issue を待つ Issue は、操作が済むのも待つ
    build = outside.prompts[0]
    assert split.CODE_SCOPE in build and made["html_url"] in build and "unmet に書かない" in build


@pytest.mark.usefixtures("on")
def test_コードも大きければ両方を分け_運用の_Issue_はコードの_Issue_をすべて待つ(repo: Path, outside: Splits) -> None:
    outside.split_answer = {**_answer(_code(26), rest=1), "operation": OPERATION}
    data = drive(repo, outside)
    assert data["status"] == "done", data["reason"]
    assert operation.LABEL not in _labels(outside, FIRST) and operation.LABEL in _labels(outside, LAST)
    assert outside.hub.afters(LAST) == ["after: #7", f"after: #{FIRST}"]
    assert "最初の範囲" in outside.prompts[0]


@pytest.mark.usefixtures("on")
def test_混ざらない_Issue_は分けず_AI_には使い分けを渡す(repo: Path, outside: Splits) -> None:
    outside.split_answer = {**_answer(_code(1)), "operation": None}
    data = drive(repo, outside)
    assert (data["status"], list(outside.hub.rows)) == ("done", [("o/r", 7)])
    assert RULE in outside.sized[0]


@pytest.mark.usefixtures("on")
def test_モードを選ぶ_AI_のファイルが目安に収まっても_操作が混ざるかを_AI_に見させる(repo: Path, outside: Splits) -> None:
    (repo / ".ndf/run").mkdir()
    job = flow.Job.open(7, repo / ".ndf/run", repo, outside)
    job.data.update(mode_files=["a.txt"])
    outside.split_answer = {**_answer(["a.txt"]), "operation": OPERATION}
    flow.drive(job, flow.load("standard"), steps.ACTIONS)
    assert operation.LABEL in _labels(outside, FIRST)


@pytest.mark.usefixtures("on")
def test_実装の後の見直しでは操作を分け直さず_起票済みの運用の_Issue_を実装の_AI_へ伝え続ける(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _limit(repo, 1)
    outside = BuiltSplits(repo)
    decide = outside.decide

    def decide_with_operation(prompt: str, cwd: Path, step: Any, schema: str) -> tuple[dict[str, Any], Any, Any]:
        answer, spent, account = decide(prompt, cwd, step, schema)
        more = {"operation": OPERATION} if schema.endswith("split.schema.json") else {}
        return {**answer, **more}, spent, account

    monkeypatch.setattr(outside, "decide", decide_with_operation)
    data = drive(repo, outside)
    assert data["status"] == "done", data["reason"]
    assert [title for title, _ in outside.filed.filed] == ["ストアへ登録する", "残り 1（1 回目の題）", "残り 2（1 回目の題）"]
    handed = "https://github.com/o/r/issues/100"
    assert handed in outside.sized[1] and RULE not in outside.sized[1]
    assert handed in outside.prompts[-1]


@pytest.mark.usefixtures("off")
def test_トグルがオフの間は_AI_が操作を返しても分けず_指示にも足さない(repo: Path, outside: Splits) -> None:
    outside.split_answer = {**_answer(_code(1)), "operation": OPERATION}
    data: dict[str, Any] = drive(repo, outside)
    assert (data["status"], list(outside.hub.rows)) == ("done", [("o/r", 7)])
    assert split.OPERATION not in data["split"]
    assert "運用の Issue" not in outside.sized[0] and "operation" not in outside.sized[0]
    assert operation.prompt_rules(split.OPERATION_RULES) == ""


def test_分割の回答の形は_操作の有無のどちらも受け付ける() -> None:
    schema = "workflow/run/split.schema.json"
    for more in ({}, {"operation": None}, {"operation": OPERATION}):
        assert not contracts.schema_errors({**_answer([]), **more}, schema)
