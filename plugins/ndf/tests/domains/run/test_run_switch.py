"""`ndf run` の途中の切り替え（#5739）: 実装の後とデプロイの前に、AI の判断で後の工程を strict へ上げる・軽い工程へ下げる。"""

from __future__ import annotations

from pathlib import Path

from .test_run import Fake, _with_phase, approved_at, run_with_mode

FEATURE = {"title": "機能を足す", "body": "一覧に絞り込みを足す"}
WORDING = {"title": "文言を直す", "body": "画面の文言だけを変える"}


def test_standard_は実装の後に危険に触れると分かれば_strict_へ上げ_設計とレビューを_strict_で進める(repo: Path) -> None:
    _with_phase(repo, "early")
    outside = Fake(repo)
    outside.issue_text = FEATURE
    outside.switches = ["up"]
    data = run_with_mode(repo, outside)
    assert (data["status"], data["mode"], data["step"]) == ("waiting", "strict", "approve_merge")
    assert outside.calls == ["mode", "ask", "ask", "ask", "check", "review", "pr"]  # テスト → 実装 → 切り替え → 設計 → 検査 → レビュー
    assert "up: 秘密・権限" in outside.decided[0] and "down: " in outside.decided[0] and "+3" in outside.decided[0]
    assert "戻し方を書く" in outside.prompts[3] and "設計も見る" in outside.prompts[4]
    assert [(m["after"], m["toward"], m["from"], m["mode"]) for m in data["mode_switches"]] == [
        ("switch_build", "up", "standard", "strict")
    ]
    data = approved_at(repo, outside, "approve_merge")
    assert (data["status"], data["mode"]) == ("done", "strict")
    assert "Mode: strict（standard から切り替えた: 切り替えを決めた理由）" in outside.bodies[0]
    assert len(outside.decided) == 1  # strict は上げた後に下げる向きを持たず、AI に聞かない


def test_standard_は実装の後に局所の変更に収まると分かれば_light_へ下げる(repo: Path) -> None:
    _with_phase(repo, "early")
    outside = Fake(repo)
    outside.issue_text = FEATURE
    outside.switches = ["down"]
    data = run_with_mode(repo, outside)
    assert (data["status"], data["mode"], data["step"]) == ("waiting", "light", "approve_merge")
    assert outside.calls == ["mode", "ask", "ask", "check", "review", "pr"]  # 設計は書かない
    assert "down: " not in outside.decided[1] and "up: " in outside.decided[1]  # デプロイの前は上げる向きだけ
    assert data["approval"]["design"]["state"] == "none"


def test_light_はデプロイの前に危険に触れると分かれば_strict_へ上げ_設計とレビューからやり直す(repo: Path) -> None:
    _with_phase(repo, "early")
    outside = Fake(repo)
    outside.issue_text = WORDING
    outside.switches = ["up"]
    data = run_with_mode(repo, outside)
    assert (data["status"], data["mode"], data["step"]) == ("waiting", "strict", "approve_merge")
    assert outside.calls == ["mode", "ask", "check", "review", "ask", "check", "review", "pr"]  # 切り替えの後は設計から
    assert "設計も見る" in outside.prompts[-1] and "無し（1 回目のレビュー）" in outside.prompts[-1]  # strict の観点で新しく読む
    assert len(outside.decided) == 1
    assert data["mode_switches"][0]["after"] == "switch_deploy"


def test_切り替えの条件に当たらなければモードのまま進む(repo: Path) -> None:
    _with_phase(repo, "early")
    outside = Fake(repo)
    outside.issue_text = WORDING
    run_with_mode(repo, outside)
    data = approved_at(repo, outside, "approve_merge")
    assert (data["status"], data["mode"], data["mode_switches"]) == ("done", "light", [])
    assert len(outside.decided) == 1
