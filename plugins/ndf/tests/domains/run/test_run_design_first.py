"""設計書か画面モックを先に作るかの判定（#7261）: 着手のときに 1 回だけ判定して本文に残し、本文にある判定には AI に聞かずに従う。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.domains.run import approved_design, design_first, design_judge, flow, leftover, requirement_gate, start_conditions
from ndf.domains.run.approved_design import ApprovedDesign
from ndf.domains.run.design_first import DOCUMENT, MOCK, UnreadableVerdict, Verdict

from .test_run_requirement_approval import BODY, World, _review
from .test_run_requirement_approval import _keep_labels as _keep_labels  # noqa: PLC0414 autouse の fixture
from .test_run_requirement_snapshot import _drive, _Edited

MOCK_FIRST = {"screen_mock": True, "design_document": False, "row": "新しいページかパネルを作る", "reason": "一覧のページを\n足す"}
WRITTEN = "- 先に作る（画面モック）: 新しいページかパネルを作る（理由: 一覧のページを 足す）"

# 見出しを改める前（#7739）の Issue の本文に残る見出し
OLD_HEADING = "## 先に作るか"


@pytest.fixture(autouse=True)
def _design_first_off() -> None:
    """conftest の同じ名前の fixture を上書きし、設計書か画面モックを先に作るかの判定を止めない。"""


def _with(row: str) -> str:
    return f"{BODY}\n{design_first.HEADING}\n\n{row}\n"


def _set(main: Path, on: bool = True) -> None:
    features = {design_judge.FEATURE: on}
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


def test_判定は_何を先に作るかが分かる見出しの下に書き_利用者への知らせも同じ言い方にする(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _set(repo)
    outside = _issue(repo)
    _drive(repo, outside)
    assert f"\n## 設計書か画面モックを先に作るか\n\n{WRITTEN}\n" in outside.body
    assert f"設計書か画面モックを先に作るかの判定: {WRITTEN.removeprefix('- ')}" in "".join(capsys.readouterr())


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_古い見出しの判定にも_AI_に聞かずに従い_章を足さない(repo: Path, newline: str) -> None:
    _set(repo)
    outside = _issue(repo, f"{BODY}\n{OLD_HEADING}\n\n- 先に作らない: 今ある部品を足すだけ\n".replace("\n", newline))
    data = _drive(repo, outside)
    assert data["status"] == "done", data["reason"]
    assert data[design_judge.KEY] == {"first": False, "makes": [], "why": "今ある部品を足すだけ"}
    assert outside.design_asked == [] and design_first.HEADING not in outside.body


def test_古い見出しの章を書き直すと_新しい見出しの_1_つの章になる(repo: Path) -> None:
    _set(repo)
    outside = _issue(repo, f"{BODY}\n{OLD_HEADING}\n\n## 補足\n\n急がない\n")
    _drive(repo, outside)
    assert _written(outside) == WRITTEN
    assert (outside.body.count(design_first.HEADING), OLD_HEADING in outside.body) == (1, False)
    assert start_conditions.section_text(outside.body, "## 補足") == "急がない"


def test_古い見出しの判定も_人が書いた所に数えない() -> None:
    assert leftover.authored_hash(f"{BODY}\n{OLD_HEADING}\n\n{WRITTEN}\n") == leftover.authored_hash(BODY)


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
    _set(repo)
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


def test_見直しの後_作業場所を作る前の書き換えにも従う(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _set(repo)
    outside = _issue(repo, BODY, "other", _review())
    reread = design_judge.reread

    def rewriting(job: flow.Job) -> None:
        outside.swap = (WRITTEN, "- 先に作る（設計書）")
        outside.rewrite()
        reread(job)

    monkeypatch.setattr(design_judge, "reread", rewriting)
    assert _drive(repo, outside)[design_judge.KEY] == {"first": True, "makes": [DOCUMENT], "why": ""}


def test_実装を始めた後の書き換えには従わない(repo: Path) -> None:
    _set(repo)
    body = _with("- 先に作らない")
    outside = _issue(repo, body)
    outside.swap = ("- 先に作らない", WRITTEN)  # PR を出すときに書き換わる
    data = _drive(repo, outside)
    assert data["status"] == "done", data["reason"]
    assert _written(outside) == WRITTEN and data[design_judge.KEY]["first"] is False


def test_判定の章を読めなければ_書き方を示して止まり_人の文を上書きしない(repo: Path) -> None:
    _set(repo)
    outside = _issue(repo, _with("モックから作ってほしい"))
    data = _drive(repo, outside)
    assert (data["status"], outside.design_asked, _written(outside)) == ("stopped", [], "モックから作ってほしい")
    assert "`## 設計書か画面モックを先に作るか` を読めない" in data["reason"]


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
