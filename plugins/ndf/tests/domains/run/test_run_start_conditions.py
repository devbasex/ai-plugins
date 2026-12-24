"""本文の `## 着手の条件` の読み書き（#6154）。"""

from __future__ import annotations

import pytest
from ndf.domains.run import start_conditions as sc

BODY = (
    "表を出す\n\n## 受け入れ条件\n\n- [ ] 一覧に出る\n\n## 着手の条件\n\n"
    "- after: devbasex/devbase#574\n"
    "- count: `is:issue is:closed in:title リファクタリング` >= 10\n"
    "- [x] human: macOS の実機で手順を行う\n"
    "\n## 進行\n\nまだ\n"
)


def test_3_種類の条件を読み_名指しした_Issue_と検索としきい値と人のチェックを分ける() -> None:
    got = sc.read_conditions(BODY)
    assert [(c["kind"], c["checked"]) for c in got] == [("after", False), ("count", False), ("human", True)]
    assert (got[0]["repo"], got[0]["number"]) == ("devbasex/devbase", 574)
    assert (got[1]["query"], got[1]["op"], got[1]["threshold"]) == ("is:issue is:closed in:title リファクタリング", ">=", 10)


def test_同じリポジトリの番号と_URL_も名指しとして読み_形の読めない行は人の作業にする() -> None:
    got = sc.read_conditions("## 着手の条件\n\n- after: #12\n- after: https://github.com/o/r/issues/3\n- after: いつか\n- 実機で見る\n")
    assert [(c["kind"], c.get("repo"), c.get("number")) for c in got] == [
        ("after", None, 12),
        ("after", "o/r", 3),
        ("human", None, None),
        ("human", None, None),
    ]


def test_満たせなかった条件を章にして本文の同じ章を置き換え_ほかの章と受け入れ条件は残す() -> None:
    section = sc.conditions_section(["after: #9", "実機で\n確かめる"])
    body = sc.put_section(BODY, section)
    assert [(c["kind"], c["text"]) for c in sc.read_conditions(body)] == [("after", "after: #9"), ("human", "human: 実機で 確かめる")]
    assert "## 受け入れ条件\n\n- [ ] 一覧に出る" in body and body.endswith("## 進行\n\nまだ\n")
    assert sc.read_conditions(sc.put_section("本文だけ", section)) == sc.read_conditions(body)  # 章が無ければ末尾に足す


def test_条件があってラベルが外れたときだけ揃った後とみなす() -> None:
    assert sc.conditions_settled(BODY, ["bug"]) is True
    assert sc.conditions_settled(BODY, [sc.LABEL]) is False
    assert sc.conditions_settled("条件の無い本文", []) is False


def test_検索は範囲の絞りが無ければこのリポジトリに絞り_しきい値と比べる() -> None:
    assert sc.with_repo("is:issue", "o/r") == "repo:o/r is:issue"
    assert sc.with_repo("org:o is:issue", "o/r") == "org:o is:issue"
    condition = sc.condition_of("- count: `is:issue` >= 10")
    assert condition is not None and (sc.reached(condition, 9), sc.reached(condition, 10)) == (False, True)


def test_決めるだけの行は_decide_として読み_条件の形に数え_チェックを付けられる() -> None:
    body = "## 着手の条件\n\n- decide: オーナーが docs/design.md の設計を承認する\n- human: 実機で見る\n"
    got = sc.read_conditions(body)
    assert [(c["kind"], c["checked"]) for c in got] == [("decide", False), ("human", False)]
    assert sc.typed("decide: 方針 A か B を選ぶ") is True
    checked = sc.check_condition(body, "decide: オーナーが docs/design.md の設計を承認する", "承認する: オーナー")
    assert checked is not None and [c["checked"] for c in sc.read_conditions(checked)] == [True, False]


def test_build_の指示は設計の承認と方針の選択を_decide_で書かせる() -> None:
    from ndf import contracts

    text = (contracts.contracts_dir() / "workflow/run/build.md").read_text(encoding="utf-8")
    assert "`decide: 決めること（選択肢か、承認する対象のファイル・PR）`" in text
    assert "設計の承認・方針の選択は human でなく decide で書く" in text
    assert "`decide: 設計の承認: <設計の PR の URL>`" in text


PR = "https://github.com/o/r/pull/12"
DESIGN = f"decide: 設計の承認: {PR}"


def test_設計の承認は_ndf_run_が書く行も_ndf_supervisor_が読む行も_1_つの形になる() -> None:
    # ndf run は満たせなかった条件を章にして本文へ書き、ndf supervisor は本文から条件を読む。どちらも同じ形を通る（#6490）
    section = sc.conditions_section([DESIGN])
    assert section == f"{sc.HEADING}\n\n- {DESIGN}\n"
    (got,) = sc.read_conditions(section)
    assert (got["kind"], got["text"], got["design"]) == ("decide", DESIGN, PR)


def test_古い形の設計の承認は新しい形に読み替え_ndf_run_も新しい形で書く() -> None:
    old = [
        f"decide: ndf-gate:1 設計 PR {PR} のマージ",
        "human: approve_design の承認を待つ #12",
        "ndf-gate:1 設計 PR o/r#12 をマージしてよいか",
    ]
    assert [sc.condition_of(f"- {line}")["text"] for line in old] == [DESIGN, "decide: 設計の承認: #12", "decide: 設計の承認: o/r#12"]  # type: ignore[index]
    assert sc.conditions_section(old[:1]) == f"{sc.HEADING}\n\n- {DESIGN}\n"


def test_設計の_PR_を指さない行と_ndf_gate_の別の番号は設計の承認に読まない() -> None:
    assert "design" not in sc.condition_of("- decide: ndf-gate:1 の文書の設計を承認する")  # type: ignore[operator]
    assert "design" not in sc.condition_of(f"- decide: ndf-gate:12 {PR}")  # type: ignore[operator]
    assert "design" not in sc.condition_of(f"- after: {PR}")  # type: ignore[operator]


def test_同じ設計の承認を古い形と新しい形で書いた本文は_1_つの条件にし_どちらかのチェックで済む() -> None:
    body = f"{sc.HEADING}\n\n- {DESIGN}\n- [x] decide: ndf-gate:1 {PR}（承認する: オーナー）\n- human: 実機で見る\n"
    got = sc.read_conditions(body)
    assert [(c["kind"], c["text"], c["checked"]) for c in got] == [("decide", DESIGN, True), ("human", "human: 実機で見る", False)]


def test_古い形の行も新しい形の文でチェックを付けられ_付けた行は新しい形になる() -> None:
    body = f"{sc.HEADING}\n\n- decide: approve_design {PR}\n"
    checked = sc.check_condition(body, DESIGN, "承認する: オーナー")
    assert checked is not None and f"- [x] {DESIGN}（承認する: オーナー）" in checked
    assert sc.check_condition(body, "decide: ndf-gate:1 設計 PR " + PR, "承認する: オーナー") == checked


def test_番号だけで書いた設計の_PR_は_Issue_と同じリポジトリの_PR_のリンクにする() -> None:
    from ndf.domains.run import design_gate

    issue = "https://github.com/o/r/issues/3"
    assert [design_gate.link_of(pr, issue) for pr in ("#12", "o/r#12", PR)] == [PR, PR, PR]


@pytest.mark.parametrize("ref", ["#12", "#R12", "redmine#12", "R#12"])
def test_after_の相手は_Redmine_のチケットのどの書き方でも同じ番号と読む(ref: str) -> None:
    got = sc.read_conditions(f"## 着手の条件\n\n- after: {ref}\n")
    assert [(c["kind"], c["repo"], c["number"]) for c in got] == [("after", None, 12)]
