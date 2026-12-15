"""`ndf run` の途中の見直し（#5739・#6033）: 差分で値が重い方へ変わったら、後の工程だけを重くし、足りない承認とレビューだけを補う。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from ndf.domains.run import flow, procedures

from .conftest import git
from .test_run import LIGHT, STANDARD, STRICT, Fake, _with_phase, approved_at, picked, run_past_design, run_with_mode

FEATURE = {"title": "機能を足す", "body": "一覧に絞り込みを足す"}
WORDING = {"title": "文言を直す", "body": "画面の文言だけを変える"}


def _early(main: Path, issue: dict, *switches: dict) -> Fake:
    _with_phase(main, "early")
    outside = Fake(main)
    outside.issue_text = issue
    outside.switches = list(switches)
    return outside


def test_設計の後に重大と分かれば_設計をやり直さずに設計のレビューから進める(repo: Path) -> None:
    outside = _early(repo, FEATURE, STRICT)
    data = run_with_mode(repo, outside)
    assert (data["status"], data["mode"], data["step"]) == ("waiting", STRICT, "approve_design")
    assert outside.calls == ["mode", "ask", "review"]  # 設計 → 見直し → 設計のレビュー
    assert "critical（重大）: 秘密・権限" in outside.decided[0] and "+1" in outside.decided[0]
    assert [(m["after"], m["from"], m["mode"]) for m in data["mode_switches"]] == [("switch_design", STANDARD, STRICT)]
    approved_at(repo, outside, "approve_design")
    data = approved_at(repo, outside, "approve_merge")
    assert (data["status"], data["mode"]) == ("done", STRICT)
    assert f"Mode: {procedures.mode_text(STRICT)}（途中で見直した: 見直した理由）" in outside.bodies[0]


def test_設計の後に軽微と分かれば_設計の承認を待たずに進む(repo: Path) -> None:
    outside = _early(repo, FEATURE, LIGHT)
    data = run_with_mode(repo, outside)
    assert (data["status"], data["mode"], data["step"]) == ("waiting", LIGHT, "approve_merge")
    assert outside.calls == ["mode", "ask", "ask", "check", "review", "pr"]
    assert "振る舞いもプログラムの構造も変えない" in outside.prompts[2]
    assert data["approvals"] == []


def test_実装の後に重い方へ変わったら_済んだ工程をやり直さず設計の承認だけを補う(repo: Path) -> None:
    outside = _early(repo, WORDING, STRICT)
    data = run_with_mode(repo, outside)
    assert (data["status"], data["mode"], data["step"]) == ("waiting", STRICT, "approve_design")
    assert outside.calls == ["mode", "ask", "check", "review"]  # 設計も設計のレビューも始めない
    assert "済んだ手続きをやり直さない" in data["approval"]["design_review"]["skipped"]
    data = approved_at(repo, outside, "approve_design")
    assert data["step"] == "approve_merge" and outside.calls[4:] == ["pr"]  # 実装もレビューもやり直さない
    data = approved_at(repo, outside, "approve_merge")
    assert (data["status"], [a["step"] for a in data["approvals"]]) == ("done", ["approve_design", "approve_merge"])


def test_補った設計の承認が却下されたら_設計からやり直す(repo: Path) -> None:
    outside = _early(repo, WORDING, STRICT)
    run_with_mode(repo, outside)
    flow.answer(flow.Job.open(7, repo / ".ndf/run", repo, outside), False, "戻し方が無い")
    data = run_with_mode(repo, outside)
    assert (data["step"], outside.calls[4:]) == ("approve_design", ["ask", "review"])
    assert approved_at(repo, outside, "approve_design")["step"] == "approve_merge"
    assert "ask" in outside.calls[6:]  # 却下されたので、補った後の工程でなく実装へ戻る


def test_局所の直しが通常と分かれば_通っていないレビューも補う(repo: Path) -> None:
    outside = _early(repo, FEATURE, STANDARD)
    local = procedures.decided(users="early", impact="local", spec_change="none")
    outside.pick_mode = lambda *args: picked(local)  # type: ignore[method-assign]
    data = run_with_mode(repo, outside)
    assert (data["step"], outside.calls) == ("approve_design", ["ask", "check"])
    data = approved_at(repo, outside, "approve_design")
    assert (data["step"], outside.calls[2:]) == ("approve_merge", ["review", "pr"])


def test_実装の差分が説明責任のある所に当たったら_承認の材料に統制の名前と残る手続きを載せる(repo: Path) -> None:
    path = repo / ".ndf/project.json"
    control = {"paths": ["a.*"], "control": "IT 業務処理統制「請求額の計算」"}
    path.write_text(json.dumps({**json.loads(path.read_text()), "change_control": {"accountability": [control]}}))
    git(repo, "commit", "-qam", "説明責任のある所")
    outside = _early(repo, WORDING)
    outside.pick_mode = lambda *args: picked(LIGHT, files=("b.txt",))  # type: ignore[method-assign]
    data = run_with_mode(repo, outside)
    assert data["mode"] == {**LIGHT, "accountability": "applies"} and data["mode_switches"][0]["after"] == "switch_deploy"
    assert data["approval"]["controls"] == [control["control"]]
    assert any("職務の分離" in p for p in data["approval"]["left_procedures"])


def test_値が変わらなければそのまま進み_差分が同じなら_AI_に聞き直さない(repo: Path) -> None:
    outside = _early(repo, WORDING)
    run_with_mode(repo, outside)
    data = approved_at(repo, outside, "approve_merge")
    assert (data["status"], data["mode"], data["mode_switches"]) == ("done", LIGHT, [])
    assert len(outside.decided) == 1  # 実装の後だけ。本番へのマージの前は差分が変わっていない


@pytest.mark.parametrize(("impact", "timing", "steps"), [("trivial", "routine", "done"), ("normal", "before", "waiting")])
def test_定型の変更は承認を省き_影響が通常なら事前として扱う(repo: Path, impact: str, timing: str, steps: str) -> None:
    path = repo / ".ndf/project.json"
    routine = [{"name": "文言", "description": "画面の文言だけの変更"}]
    path.write_text(json.dumps({**json.loads(path.read_text()), "change_control": {"routine_changes": routine}}))
    git(repo, "commit", "-qam", "定型の変更")
    outside = _early(repo, WORDING)
    outside.pick_mode = lambda *args: picked({"impact": impact, "spec_change": "none"}, routine="文言")  # type: ignore[method-assign]
    data = run_with_mode(repo, outside)
    assert (data["mode"]["timing"], data["status"]) == (timing, steps)


@pytest.mark.parametrize(("name", "step"), [("standard", "approve_merge"), ("prototype", "merge")])
def test_モードを_1_つの名前で持っていた記録は値の組に読み替えて続ける(repo: Path, name: str, step: str) -> None:
    outside = _early(repo, FEATURE)
    run_past_design(repo, outside)
    job = flow.Job.open(7, repo / ".ndf/run", repo, outside)
    job.data.update(mode=name, step=step, status="stopped")
    flow.keep(job)
    data = run_with_mode(repo, outside)
    # 名前は利用者を持たないので、宛て先のフェーズ（early）で埋める。分からないときの値（production）にしない
    assert data["mode"] == procedures.of_record(name, "early") and data["mode"]["users"] == ("initial" if name == "prototype" else "early")
    assert (data["step"], data["status"]) == (("approve_merge", "waiting") if name == "standard" else ("close", "done"))


def test_実装の後の見直しでは軽い方へ変えず_検証ブランチの工程を残す(repo: Path) -> None:
    outside = _early(repo, FEATURE, STANDARD, LIGHT)  # 設計の後は通常のまま、実装の後に AI が軽微を返す
    run_with_mode(repo, outside)
    data = approved_at(repo, outside, "approve_design")
    assert (data["step"], data["mode"], data["mode_switches"]) == ("approve_merge", STANDARD, [])
    assert len(outside.decided) == 2 and "verify" in [t["step"] for t in data["times"]]


def test_設計の後の見直しなら軽い方へ変える(repo: Path) -> None:
    outside = _early(repo, FEATURE, LIGHT)
    data = run_with_mode(repo, outside)
    assert data["mode"] == LIGHT and data["mode_switches"][0]["after"] == "switch_design"
