"""設計の承認と `decide:` の行の承認は、誰がいつ承認したかの記録だけで決まる（#6597・devbasex/nd-factory#1498）。

計画が人の要望をそのまま写した `## ndf supervisor の追記` の「承認の後に行う」という文を、「承認」の語の数で承認済みと読み、
承認の質問を出さずに Issue を終わったと知らせていた。"""

from __future__ import annotations

import pytest
from ndf.domains.run import criteria_marks, leftover

DESIGN = "decide: 設計の承認: https://github.com/o/r/pull/1517"
OPEN = f"表を出す\n\n## 受け入れ条件\n\n- [ ] 一覧に出る\n- [ ] {DESIGN}\n"
HEADINGS = (leftover.PROGRESS_SECTION, criteria_marks.NOTES_HEADING)
# 起きたときの要望の文（devbasex/nd-factory#1498）
INCIDENT = "- ステージ 3 は設計のオーナーの承認（decide: 設計の承認）の後に、子の Issue に分けて行う"


def _notes(*lines: str) -> str:
    return f"{OPEN}\n{criteria_marks.NOTES_HEADING}\n\n" + "\n".join(lines) + "\n"


def _approved(body: str) -> bool:
    """設計の承認が決まったか、を 2 つのエントリポイント（計画の待ち・閉じる根拠）の両方で読む。2 つが食い違えば落ちる。"""
    waits = leftover.design_waits([DESIGN], body)
    closes = criteria_marks.approved_decisions(body, HEADINGS) != {}
    assert waits is not closes
    return closes


def test_承認の後に行うという追記を持つ_Issue_は設計の承認を待つ() -> None:
    assert leftover.design_waits([DESIGN], _notes(INCIDENT)) is True
    assert criteria_marks.approved_decisions(_notes(INCIDENT), HEADINGS) == {}


@pytest.mark.parametrize(
    "line",
    [
        f"- ステージ 3 は {DESIGN} の承認の後に行う",
        f"- {DESIGN} の承認を受けてから作る",
        f"- 承認の前に {DESIGN} を見直す（オーナー・2026-12-19）",
        f"- {DESIGN} が承認されたら、承認の後に子の Issue を作る",
        f"- 要望「#7 を承認する」で、オーナーが {DESIGN} を承認した（2026-12-19T10:17Z）",  # 定めた形でない手書き
    ],
)
@pytest.mark.parametrize("heading", HEADINGS)
def test_これからの承認を書いた文と定めた形でない行は承認の記録と読まない(heading: str, line: str) -> None:
    assert _approved(f"{OPEN}\n{heading}\n\n{line}\n") is False


@pytest.mark.parametrize(
    "line",
    [
        f"- 承認する: {DESIGN}",  # 回答者と時刻が無い
        f"- 承認する: {DESIGN}（オーナー）",  # 時刻が無い
        f"- 承認する: {DESIGN}（オーナー・あとで）",  # 時刻と読めない
        f"- 変更要求: {DESIGN}（オーナー・2026-12-19T10:17Z） 表を直す",  # 承認でない回答
        "- 承認する: decide: 方針の選択: 表か一覧か（オーナー・2026-12-19T10:17Z）",  # ほかの判断
        f"- [ ] {DESIGN}（承認する: オーナー・2026-12-19T10:17Z）",  # チェックの無い行
    ],
)
def test_記録かどうか決められない行は承認されていない側へ倒す(line: str) -> None:
    assert _approved(_notes(line)) is False


TICKED = f"- [x] {DESIGN}（承認する: オーナー・2026-12-19T10:17Z）"


@pytest.mark.parametrize(
    "body",
    [
        _notes(f"- 承認する: {DESIGN}（オーナー・2026-12-19T10:17:00+00:00） 名前は後で揃える"),
        OPEN.replace("表を出す", f"表を出す\n\n{leftover.PROGRESS_SECTION}\n\n- 承認する: {DESIGN}（回答した人の名前なし・2026-12-19）"),
        f"{OPEN}\n## 着手の条件\n\n{TICKED}\n",
    ],
)
def test_承認と読むのは_ndf_ask_の回答を写した行か_着手の条件のチェックの付いた行だけ(body: str) -> None:
    assert _approved(_notes(INCIDENT) + body) is True


@pytest.mark.parametrize("heading", ["## 着手の条件", "## 受け入れ条件"])
def test_変更要求でチェックの付いた行は_設計の承認の記録と読まない(heading: str) -> None:
    row = f"- [x] {DESIGN}（変更要求: オーナー・2026-12-19）"
    assert leftover.design_waits([DESIGN], f"本文\n\n{heading}\n\n{row}\n") is True  # #7192


def test_受け入れ条件のチェックの付いた行も承認の記録と読む() -> None:
    body = f"表を出す\n\n## 受け入れ条件\n\n{TICKED}\n\n{criteria_marks.NOTES_HEADING}\n\n{INCIDENT}\n"
    assert leftover.design_waits([DESIGN], body) is False
    assert leftover.design_waits([DESIGN], body.replace("- [x]", "- [ ]")) is True


def test_ほかの判断の_decide_の行も_approved_decisions_は同じ記録の形で読む() -> None:
    choice = "decide: 方針の選択: 表か一覧か"
    body = f"## 受け入れ条件\n\n- [ ] {choice}\n\n{criteria_marks.NOTES_HEADING}\n\n"
    assert criteria_marks.approved_decisions(f"{body}- {choice} は承認の後に決める\n", HEADINGS) == {}
    hit = criteria_marks.approved_decisions(f"{body}- 承認する: {choice}（オーナー・2026-12-19）\n", HEADINGS)
    assert list(hit) == ["decide方針の選択表か一覧か"]
