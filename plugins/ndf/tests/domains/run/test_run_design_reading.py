"""設計の承認の文は、待つ側と質問を作る側が同じ 1 つの関数（`design_gate.asks`）で見分ける（#6670・devbasex/nd-factory#1589）。

「設計の承認（オーナー）。…」の形の残りを、待つ側は設計の承認と読み、質問を作る側は読まなかった。Issue は質問を出さずに待ち続けた。"""

from __future__ import annotations

import pytest
from ndf.domains.run import criteria_marks, leftover
from ndf.domains.run import start_conditions as sc

PR = "https://github.com/o/r/pull/70"
HEADINGS = (leftover.PROGRESS_SECTION, criteria_marks.NOTES_HEADING)
# 起きたときの残りの文（devbasex/nd-factory#1589）
INCIDENT = (
    "decide: 設計の承認（オーナー）。モック docs/nd-factory/mock/panels/index.html を見せたうえで、"
    "docs/nd-factory/panel-layout.md の「承認で決めること」の 9 項目を承認する"
)
DESIGNS = [
    INCIDENT,
    "decide: 設計の承認: <この設計の PR の URL>",  # #6551
    "decide: 設計の承認（オーナー）: 仕分けの表",  # #6524
    f"decide: 設計の承認（オーナー）: {PR}",  # #6554
    f"decide: 設計の承認: {PR}",
]
# 設計の承認の後にすることを書いた文（#6597）
AFTERWARDS = [
    "decide: 設計の承認の後に、子の Issue を起票する",
    "decide: 設計の承認（オーナー）の後に、子の Issue を起票する",
    "decide: 設計の承認を受けて、子の Issue を起票する",
    "after: o/r#7 の設計の承認の後に、子の Issue を起票する",
]


def test_設計の承認_で始まらない形の残りも_設計の_PR_の_URL_を持つ_1_行になり_承認の質問が_1_件出る() -> None:
    filled = sc.with_design_pr([INCIDENT, "作りの残りが未実装"], PR)
    assert filled == [f"decide: 設計の承認: {PR}", "作りの残りが未実装"]
    assert sc.design_approvals(filled) == [f"decide: 設計の承認: {PR}"]


@pytest.mark.parametrize("text", DESIGNS)
def test_待つ側が設計の承認と読む文は_必ず質問を作る側の設計の承認に_1_件当たる(text: str) -> None:
    assert criteria_marks.design_pending("", [text], HEADINGS) is True
    assert sc.design_approvals(sc.with_design_pr([text], PR)) == [f"decide: 設計の承認: {PR}"]


@pytest.mark.parametrize("text", AFTERWARDS)
def test_設計の承認の後にすることを書いた文は_待つ側も質問を作る側も設計の承認と読まない(text: str) -> None:
    assert criteria_marks.design_pending("", [text], HEADINGS) is False
    assert sc.with_design_pr([text], PR) == [text] and sc.design_approvals([text]) == []


@pytest.mark.parametrize(
    ("line", "own"),
    [
        ("after: o/r#7 の設計の承認の後に、子の Issue を起票する", True),
        ("after: #7", True),
        ("after: https://github.com/O/R/issues/7", True),
        ("after: o/r#70", False),  # ほかの番号
        ("after: x/y#7", False),  # ほかのリポジトリ
        ("human: #7 を見る", False),
    ],
)
def test_その_Issue_自身を待つ_after_の行を見分ける(line: str, own: bool) -> None:
    assert sc.waits_on_self([line], "o/r", 7) is own
