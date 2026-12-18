"""本文の `## 着手の条件` の読み書き（#6154）。"""

from __future__ import annotations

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
