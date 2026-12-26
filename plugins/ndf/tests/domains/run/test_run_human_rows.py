"""`ndf run` が残す `human:` の行に、手順（開く所・すること・よい状態）と行える場所を添える（#7055）。"""

from __future__ import annotations

from pathlib import Path

import pytest
from ndf.domains.run import flow, human_guide, human_rows, start_conditions

from .test_run import Fake, drive

BARE = "human: 一覧の件数を見る"
GUIDE = human_guide.Guide("https://example.com/list", "絞り込みを押す", "件数が減る", "特定の OS の実機", "Safari", "iPhone")
PROCEDURE = "docs/app/test-procedure/list.md#1. 件数（絞り込み）を見る"
ANSWER = {"row": 1, **{k: v for k, v in GUIDE._asdict().items() if k != "procedure"}}
GUIDED = human_guide.with_guide(BARE, GUIDE)


def test_AI_が残した手順の無い_human_の行だけに_手順と行える場所を添えて着手の条件に残す(repo: Path) -> None:
    outside = Fake(repo)
    check = "check: pc: 起動を見る"
    outside.unmet = (check, BARE)
    outside.guides = [ANSWER]
    data = drive(repo, outside)
    assert flow.issue_result(data) == flow.PARTIAL
    assert data["unmet"] == [check, GUIDED] and outside.waited == [(7, [check, GUIDED])]
    assert human_guide.read_guide(outside.waited[0][1][1]) == GUIDE
    assert len(outside.guiding) == 1 and f"1. {BARE}" in outside.guiding[0] and check not in outside.guiding[0]
    assert f"- {GUIDED}" in outside.bodies[0]  # PR の本文にも手順ごと載る
    assert human_guide.FORM in outside.prompts[0]  # 実装の AI にも、はじめから形を伝える


def test_手順が揃わなければ_PR_を出さずに止まり_続きは実装からやり直さない(repo: Path) -> None:
    outside = Fake(repo)
    outside.unmet = (BARE,)
    data = drive(repo, outside)  # AI が行を返さない
    assert (data["status"], data["step"]) == (flow.STOPPED, "check") and BARE in data["reason"]
    assert "pr" not in outside.calls
    outside.guides = [ANSWER]
    data = drive(repo, outside)
    assert data["unmet"] == [GUIDED] and outside.calls.count("ask") == 1


def test_Issue_に既にある手順の無い行は_直させずに今と同じに残す(repo: Path) -> None:
    outside = Fake(repo)
    outside.issue_text = {"title": "直す", "body": f"直す\n\n## 着手の条件\n\n- [ ] {BARE}\n"}
    outside.unmet = (BARE,)
    data = drive(repo, outside)
    assert data["unmet"] == [BARE] and outside.guiding == [] and outside.waited == [(7, [BARE])]


@pytest.mark.parametrize(
    ("row", "lacking"),
    [
        (GUIDED, False),
        (GUIDED.replace("【よい状態】 件数が減る ", ""), True),
        (GUIDED.replace("特定の OS の実機: iPhone: Safari", "どこか"), True),
        (GUIDED.replace("iPhone: ", ""), True),  # OS が決まった語で無い
        (GUIDED.replace("特定の OS の実機: iPhone: Safari", "スマートフォン"), False),
        (GUIDED.replace("【行える場所】", f"【テスト手順書】 {PROCEDURE} 【行える場所】"), False),
        (GUIDED.replace("【行える場所】", "【テスト手順書】 docs/app/list.md 【行える場所】"), True),  # 見出しが無い
        ("check: pc: 起動を見る", False),
        ("decide: 表か一覧か", False),
        ("未実装", False),  # コードの作業なので、人の行にならない
    ],
)
def test_手順か行える場所か必要な_OS_の欠けた_human_の行だけを見つける(row: str, lacking: bool) -> None:
    assert bool(human_rows.rows_without_guide([row], "本文")) is lacking


@pytest.mark.parametrize("place", human_guide.PLACES)
@pytest.mark.parametrize("detail", [None, "iOS 18"])
@pytest.mark.parametrize("note", ["", "（#3・PR #5）", "（期待どおり: 2026-12-23）"])
def test_書いた手順は_後ろに出どころか済んだ記録が付いても同じに読める(place: str, detail: str | None, note: str) -> None:
    guide = GUIDE._replace(place=place, detail=detail, os=None)
    text = human_guide.with_guide(BARE, guide) + note
    assert (human_guide.without_guide(text), human_guide.read_guide(text)) == (BARE, guide)


@pytest.mark.parametrize("os", human_guide.OSES)
@pytest.mark.parametrize("detail", [None, "Safari"])
@pytest.mark.parametrize("procedure", [None, PROCEDURE])
@pytest.mark.parametrize("note", ["", "（#3・PR #5）", "（期待どおり: 2026-12-23）"])
def test_OS_の語とテスト手順書の場所を書いた行を_検査が通し_同じに読める(
    os: str, detail: str | None, procedure: str | None, note: str
) -> None:
    guide = GUIDE._replace(os=os, detail=detail, procedure=procedure)
    text = human_guide.with_guide(BARE, guide) + note
    assert human_rows.rows_without_guide([text], "本文") == []
    assert (human_guide.without_guide(text), human_guide.read_guide(text)) == (BARE, guide)


def test_OS_だけが欠けた行は_AI_に書かせ_書いてあったテスト手順書の場所を残す(repo: Path) -> None:
    outside = Fake(repo)
    outside.unmet = (human_guide.with_guide(BARE, GUIDE._replace(os=None, procedure=PROCEDURE)),)
    outside.guides = [ANSWER]
    assert drive(repo, outside)["unmet"] == [human_guide.with_guide(BARE, GUIDE._replace(procedure=PROCEDURE))]


def test_補足のかっこは外して書き_書きかけの手順は置き換える() -> None:
    text = human_guide.with_guide(f"{BARE} 【開く所】 一覧", GUIDE._replace(detail="Safari（最新）"))
    assert text.count("【開く所】") == 1 and human_guide.read_guide(text) == GUIDE._replace(detail="Safari 最新")


def test_同じ文の行は_手順を添えた方だけを着手の条件に書く() -> None:
    section = start_conditions.conditions_section([BARE, GUIDED, "human: 別の画面を見る"])
    assert section == f"## 着手の条件\n\n- {GUIDED}\n- human: 別の画面を見る\n"
