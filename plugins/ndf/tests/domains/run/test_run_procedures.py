"""モード（5 つの軸の値の組）から組み立てる手続きと工程（#6033）。期待値は docs/ndf/methodology.md の表。"""

from __future__ import annotations

import pytest
from ndf.domains.run import procedures


def _done(mode: dict) -> dict[str, str]:
    """手続きの id → 中身。"""
    return {p.id: p.do for p in procedures.steps_for(mode)}


def _steps(mode: dict) -> list[str]:
    return [s["id"] for s in procedures.workflow_of(mode)["steps"]]


def test_作る人だけの通常の変更は_設計とレビューと承認を掛けず_仕様の理解は省かない() -> None:
    mode = procedures.decided(users="initial", impact="normal", spec_change="behavior")
    done = _done(mode)
    assert _steps(mode) == ["prepare", "build", "docs", "check", "pr", "merge", "close"]
    assert (done["acceptance"], done["test"]) == ("1〜3 行", "主な流れだけ")
    assert {p.purpose for p in procedures.steps_for(mode)} == {"G1", "G5", "G6"}
    assert done["reading"] == "区切り（リリースごと）にまとめて読む"


def test_運用中の重大で説明責任のある変更は_重い手続きと_G4_をすべて掛ける() -> None:
    mode = procedures.decided(users="production", impact="critical", accountability="applies", spec_change="decision")
    done = _done(mode)
    assert _steps(mode) == [
        "prepare", "design", "switch_design", "review_design", "approve_design", "build", "docs", "check", "review",
        "switch_deploy", "pr", "verify", "switch_merge", "approve_merge", "merge", "close",
    ]  # fmt: skip
    assert (done["design"], done["design_review"], done["review"]) == ("要求定義書・設計書・詳細設計書", "1 回", "2 回まで")
    assert (done["verify"], done["rollback"]) == ("通す", "先に書いて確かめる") and done["rollout"].startswith("段階的に")
    assert (done["impact_analysis"], done["design_approval"], done["release_approval"]) == ("利用者への影響・移行・戻し方", "取る", "取る")
    g4 = [p.id for p in procedures.steps_for(mode) if p.purpose == "G4"]
    assert g4 == ["approval_record", "separation", "evidence", "approved_only", "retention", "periodic_review"]
    assert done["reading"] == "作る前に読む"
    merge = procedures.workflow_of(mode)["steps"][-2]
    assert (merge["id"], merge["freeze"]) == ("merge", True)


def test_運用中の局所の緊急の変更は_承認を事後に回し_再現するテストを残す() -> None:
    mode = procedures.decided(users="production", impact="local", spec_change="none", timing="after")
    done = _done(mode)
    assert _steps(mode) == ["prepare", "build", "docs", "check", "switch_deploy", "pr", "switch_merge", "merge", "close"]
    assert (done["test"], done["release_approval"]) == ("再現するテストを先に", "期限の内に事後に取る")
    assert "verify" not in done and "freeze" not in done  # 検証環境は省き、変更を止める期間でも出す
    assert any("リリースの承認: 期限の内に" in line for line in procedures.left_to_people(mode))
    audited = _done({**mode, "accountability": "applies"})
    assert "evidence" in audited and "事後" in audited["separation"]


def test_定型の変更は変更ごとの_G3_の承認を省き_説明責任があれば_G4_の承認と証跡は残す() -> None:
    mode = procedures.decided(users="production", impact="trivial", spec_change="none", timing="routine")
    assert _steps(mode) == ["prepare", "build", "docs", "check", "review", "switch_deploy", "pr", "switch_merge", "merge", "close"]
    assert "release_approval" not in _done(mode)
    audited = {**mode, "accountability": "applies"}
    assert "evidence" in _done(audited) and "approve_merge" in _steps(audited)


@pytest.mark.parametrize(("impact", "rounds", "design"), [("trivial", 1, False), ("local", None, False), ("normal", 2, True)])
def test_影響ごとに設計の承認とレビューの回数が変わる(impact: str, rounds: int | None, design: bool) -> None:
    steps = {s["id"]: s for s in procedures.workflow_of(procedures.decided(users="early", impact=impact))["steps"]}
    assert (steps["review"]["rounds"] if "review" in steps else None, "approve_design" in steps) == (rounds, design)
    assert "approve_merge" in steps and "review_design" not in steps and "rules" in steps["build"]


def test_分からない値は方法論の分からないときの値になる() -> None:
    assert procedures.decided() == {
        "users": "production", "impact": "critical", "accountability": "none", "spec_change": "decision", "timing": "before",
    }  # fmt: skip
    assert procedures.touched_controls({}, ["src/billing/a.py"]) == []
    with pytest.raises(ValueError):
        procedures.of_record({"users": "production"})


def test_変えるファイルと設定の一覧から説明責任のある所の統制を選ぶ() -> None:
    rows = [{"paths": ["src/billing/**"], "control": "請求"}, {"paths": ["src/auth/**", "infra"], "control": "権限"}]
    project = {"change_control": {"accountability": rows}}
    assert procedures.touched_controls(project, ["infra/main.tf", "README.md"]) == ["権限"]
    assert procedures.touched_controls(project, ["README.md"]) == []


def test_初期開発のモードの_1_行は判定していない影響と仕様の変化を値で載せない() -> None:
    text = procedures.mode_text(procedures.decided(users="initial"))
    assert "重大" not in text and "影響と仕様の変化は初期開発なので判定しない" in text
    assert "重大" in procedures.mode_text(procedures.decided(users="production", impact="critical"))
