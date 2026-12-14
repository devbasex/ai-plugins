"""`ndf run` の途中の切り替え（#5739）: 設計の後とデプロイの前に、AI の判断で後の工程を strict へ上げる・軽い工程へ下げる。"""

from __future__ import annotations

from pathlib import Path

from .test_run import Fake, _with_phase, approved_at, run_with_mode

FEATURE = {"title": "機能を足す", "body": "一覧に絞り込みを足す"}
WORDING = {"title": "文言を直す", "body": "画面の文言だけを変える"}


def test_standard_は設計の後に危険に触れると分かれば_strict_へ上げ_設計のレビューから進める(repo: Path) -> None:
    _with_phase(repo, "early")
    outside = Fake(repo)
    outside.issue_text = FEATURE
    outside.switches = ["up"]
    data = run_with_mode(repo, outside)
    assert (data["status"], data["mode"], data["step"]) == ("waiting", "strict", "approve_design")
    assert outside.calls == ["mode", "ask", "review"]  # 設計 → 切り替えで上げる → strict の設計のレビュー
    assert "up: 秘密・権限" in outside.decided[0] and "down: " in outside.decided[0] and "+1" in outside.decided[0]
    assert [(m["after"], m["toward"], m["from"], m["mode"]) for m in data["mode_switches"]] == [
        ("switch_design", "up", "standard", "strict")
    ]
    approved_at(repo, outside, "approve_design")
    data = approved_at(repo, outside, "approve_merge")
    assert (data["status"], data["mode"]) == ("done", "strict")
    assert "Mode: strict（standard から切り替えた: 切り替えを決めた理由）" in outside.bodies[0]
    assert len(outside.decided) == 1  # strict は上げた後に下げる向きを持たず、AI に聞かない


def test_standard_は設計の後に局所の変更に収まると分かれば_light_へ下げ_設計の承認を待たない(repo: Path) -> None:
    _with_phase(repo, "early")
    outside = Fake(repo)
    outside.issue_text = FEATURE
    outside.switches = ["down"]
    data = run_with_mode(repo, outside)
    assert (data["status"], data["mode"], data["step"]) == ("waiting", "light", "approve_merge")
    assert outside.calls == ["mode", "ask", "ask", "check", "review", "pr"]
    assert "振る舞いもプログラムの構造も変えない" in outside.prompts[2]  # light の実装の決まりで書く
    assert "down: " not in outside.decided[1] and "up: " in outside.decided[1]  # デプロイの前は上げる向きだけ
    assert [a["step"] for a in data["approvals"]] == []


def test_light_はデプロイの前に危険に触れると分かれば_strict_へ上げ_設計から進め直す(repo: Path) -> None:
    _with_phase(repo, "early")
    outside = Fake(repo)
    outside.issue_text = WORDING
    outside.switches = ["up"]
    data = run_with_mode(repo, outside)
    assert (data["status"], data["mode"], data["step"]) == ("waiting", "strict", "approve_design")
    assert outside.calls == ["mode", "ask", "check", "review", "ask", "review"]  # 実装 → 切り替えで上げる → 設計 → 設計のレビュー
    assert len(outside.decided) == 1  # 上げた後の strict の切り替えの工程は下げる向きを外し、AI に聞かない
    assert data["mode_switches"][0]["after"] == "switch_deploy"


def test_切り替えの条件に当たらなければモードのまま進む(repo: Path) -> None:
    _with_phase(repo, "early")
    outside = Fake(repo)
    outside.issue_text = WORDING
    run_with_mode(repo, outside)
    data = approved_at(repo, outside, "approve_merge")
    assert (data["status"], data["mode"], data["mode_switches"]) == ("done", "light", [])
    assert len(outside.decided) == 1
