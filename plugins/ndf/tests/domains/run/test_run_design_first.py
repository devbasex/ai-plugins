"""設計書か画面モックを先に作るかの判定（#7261）: 着手のときに 1 回だけ判定して本文に残し、本文にある判定には AI に聞かずに従う。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.domains.run import approved_design, design_first, design_judge, leftover, requirement_gate, start_conditions
from ndf.domains.run.approved_design import ApprovedDesign
from ndf.domains.run.design_first import DOCUMENT, MOCK, UnreadableVerdict, Verdict

from .test_run_requirement_approval import BODY, World, _review
from .test_run_requirement_approval import _keep_labels as _keep_labels  # noqa: PLC0414 autouse の fixture
from .test_run_requirement_snapshot import FIRST, _approve, _drive, _Edited

MOCK_FIRST = {"screen_mock": True, "design_document": False, "row": "新しいページかパネルを作る", "reason": "一覧のページを\n足す"}
WRITTEN = "- 先に作る（画面モック）: 新しいページかパネルを作る（理由: 一覧のページを 足す）"


def _with(row: str) -> str:
    return f"{BODY}\n{design_first.HEADING}\n\n{row}\n"


def _set(main: Path, on: bool = True, approval: bool = False) -> None:
    features = {design_judge.FEATURE: on, requirement_gate.FEATURE: approval}
    (main / ".ndf/settings.json").write_text(json.dumps({"version": 1, "features": features}), encoding="utf-8")


def _issue(main: Path, body: str = BODY, kind: str = "other", *answers: dict[str, Any]) -> _Edited:
    outside = _Edited(main, World(body), kind, *answers)
    outside.design_answer = MOCK_FIRST
    return outside


def _written(outside: _Edited) -> Optional[str]:
    return start_conditions.section_text(outside.body, design_first.HEADING)


@pytest.mark.parametrize("mode", ["prototype", "standard", "strict"])
def test_着手のときに_AI_が基準に当てて判定し_結果と当たった行を本文に_1_行残す(repo: Path, mode: str) -> None:
    _set(repo)
    outside = _issue(repo)
    data = _drive(repo, outside, mode)
    assert (_written(outside), len(outside.design_asked)) == (WRITTEN, 1)
    guideline = (Path(__file__).parents[3] / design_judge.GUIDELINE).read_text(encoding="utf-8").strip()
    assert guideline in outside.design_asked[0]
    assert data[design_judge.KEY] == {"first": True, "makes": [MOCK], "why": WRITTEN.partition(": ")[2]}


def test_起票のときに書かれた判定があれば_AI_に聞かずに従う(repo: Path) -> None:
    _set(repo)
    body = _with("- 先に作らない: 今ある部品を足すだけ")
    outside = _issue(repo, body)
    data = _drive(repo, outside)
    assert data["status"] == "done", data["reason"]
    assert data[design_judge.KEY] == {"first": False, "makes": [], "why": "今ある部品を足すだけ"}
    assert (outside.design_asked, _written(outside)) == ([], "- 先に作らない: 今ある部品を足すだけ")


@pytest.mark.parametrize("mode", ["light", "hotfix"])
def test_light_と_hotfix_では判定せず_本文も変えない(repo: Path, mode: str) -> None:
    _set(repo, approval=True)
    outside = _issue(repo, kind="new_feature")
    data = _drive(repo, outside, mode)
    assert outside.design_asked == [] and design_judge.KEY not in data
    assert "ask" in outside.calls and _written(outside) is None and not requirement_gate.has_condition(outside.body)


def test_トグルが_Off_なら判定せず_本文も変えない(repo: Path) -> None:
    _set(repo, on=False)
    outside = _issue(repo)
    data = _drive(repo, outside)
    assert data["status"] == "done", data["reason"]
    assert outside.design_asked == [] and design_judge.KEY not in data and _written(outside) is None


def test_承認を待つ間に人が書き換えた判定に_実装を始める前なら従う(repo: Path) -> None:
    _set(repo, approval=True)
    outside = _issue(repo, BODY, "new_feature", _review(to_decide=[]))
    assert _drive(repo, outside)["status"] == "stopped" and _written(outside) == WRITTEN
    outside.swap = (WRITTEN, "- 先に作らない（作ってから直す）")
    outside.rewrite()
    _approve(outside, FIRST)
    data = _drive(repo, outside)
    assert data["status"] == "done", data["reason"]
    assert data[design_judge.KEY] == {"first": False, "makes": [], "why": "作ってから直す"} and len(outside.design_asked) == 1


def test_見直しの後_作業場所を作る前の書き換えにも従う(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _set(repo)
    outside = _issue(repo)
    decide = outside.decide

    def rewriting(prompt: str, cwd: Path, step: object, schema: str) -> Any:
        if schema.endswith("split.schema.json") and outside.swap is None and WRITTEN in outside.body:
            outside.swap = (WRITTEN, "- 先に作る（設計書）")
            outside.rewrite()
        return decide(prompt, cwd, step, schema)

    monkeypatch.setattr(outside, "decide", rewriting)
    assert _drive(repo, outside)[design_judge.KEY] == {"first": True, "makes": [DOCUMENT], "why": ""}


def test_実装を始めた後の書き換えには従わない(repo: Path) -> None:
    _set(repo)
    outside = _issue(repo)
    outside.swap = (WRITTEN, "- 先に作らない")  # PR を出すときに書き換わる
    data = _drive(repo, outside)
    assert data["status"] == "done", data["reason"]
    assert _written(outside) == "- 先に作らない" and data[design_judge.KEY]["first"] is True


def test_判定の章を読めなければ_書き方を示して止まり_人の文を上書きしない(repo: Path) -> None:
    _set(repo)
    outside = _issue(repo, _with("モックから作ってほしい"))
    data = _drive(repo, outside)
    assert (data["status"], outside.design_asked, _written(outside)) == ("stopped", [], "モックから作ってほしい")
    assert design_first.HEADING in data["reason"]


@pytest.mark.parametrize(
    ("row", "verdict"),
    [
        (WRITTEN, Verdict(True, (MOCK,), WRITTEN.partition(": ")[2])),
        ("- 先に作る（設計書・画面モック）", Verdict(True, (MOCK, DOCUMENT), "")),
        ("* 先に作る(設計書)：頼まれた  ", Verdict(True, (DOCUMENT,), "頼まれた")),
        ("- 先に作る", Verdict(True, (), "")),
        ("- 先に作らない", Verdict(False, (), "")),
        ("", None),
    ],
)
def test_人が書く形も同じ判定として読み_書いた形を読み戻せる(row: str, verdict: Optional[Verdict]) -> None:
    assert design_first.verdict_of(_with(row)) == design_first.verdict_of(_with(row).replace("\n", "\r\n")) == verdict
    if verdict is not None:
        assert design_first.verdict_of(_with(design_first.verdict_line(verdict))) == verdict


@pytest.mark.parametrize("row", ["- 先に作る\n- 先に作らない", "- 先に作る（動画）", "- 先に作るかもしれない"])
def test_1_つに決まらない判定は読まない(row: str) -> None:
    with pytest.raises(UnreadableVerdict):
        design_first.verdict_of(_with(row))


def test_判定と設計の記録は_人が書いた所に数えず_設計の記録は書いた形を読み戻せる() -> None:
    design = ApprovedDesign("https://github.com/o/r/pull/8", "a" * 40, ("docs/design.md", "issues/7/mock/list--pc.png"))
    noted = start_conditions.put_section(
        _with(WRITTEN), f"{approved_design.HEADING}\n\n{approved_design.design_lines(design)}\n", approved_design.HEADING
    )
    assert approved_design.approved_of(noted) == design
    assert leftover.authored_hash(noted) == leftover.authored_hash(BODY)
    assert approved_design.approved_of(BODY) is None
    assert approved_design.approved_of(noted.replace("- 承認したコミット", "- 前のコミット")) is None
