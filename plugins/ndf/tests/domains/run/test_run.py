"""`ndf run` の要点: 最後まで通る・検査の失敗で AI を呼び直して上限で止まる・もう一度実行すると続きから進む。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, Iterable, Optional

import pytest
from ndf.adapters.github import Pull
from ndf.domains.run import flow, steps
from ndf.domains.run.outside import Answer, Behind, Conflict, Failed, Mode, Outside, Review
from strategy_fixture import section

from .conftest import git


class Fake(Outside):
    """AI と GitHub の差し替え。`failing` は検査が落ちる残りの回数。"""

    def __init__(self, main: Path):
        super().__init__(main, "o/r", "Read")
        self.calls: list[str] = []
        self.prompts: list[str] = []
        self.failing = 0
        self.merge_errors: list[Exception] = []
        self.bases: list[str] = []
        self.heads: list[str] = []
        self.methods: list[Optional[str]] = []
        self.bodies: list[str] = []
        self.issue_text = {"title": "直す", "body": "本文 {そのまま}"}
        self.summary = "要約"
        self.unmet: tuple[str, ...] = ()
        self.findings: list[list[dict]] = []  # レビューの回ごとの指摘。尽きたら指摘なし
        self.envs: list[Optional[dict]] = []  # AI と検査へ渡した環境
        self.dropped: list[tuple[Path, bool]] = []  # compose の環境を消した作業場所と、そのとき作業場所が残っていたか
        self.switches: list[str] = []  # 切り替えの工程で選ぶ向き。尽きたら stay
        self.decided: list[str] = []  # 切り替えの工程へ渡した指示

    def ask(self, prompt: str, worktree: Path, seconds: float, env: Optional[dict] = None) -> Answer:
        self.calls.append("ask")
        self.envs.append(env)
        self.prompts.append(prompt)
        (worktree / "a.txt").write_text(f"{len(self.prompts)}\n")
        return Answer(self.summary, "題", 0.5, self.unmet)

    def command(self, command: str, worktree: Path, seconds: float, env: Optional[dict] = None) -> Optional[str]:
        self.calls.append("check")
        self.envs.append(env)
        self.failing -= 1
        return "だめな所" if self.failing >= 0 else None

    def issue(self, number: int) -> dict:
        return self.issue_text

    def pick_mode(self, prompt: str, cwd: Path, step: object, schema: str) -> Mode:
        """AI の代わりに、文言だけの Issue は light、ほかは standard を選ぶ。"""
        self.calls.append("mode")
        self.prompts.append(prompt)
        return Mode("light" if "文言" in self.issue_text["title"] else "standard", ["a.txt"], "選んだ理由", 0.25)

    def decide(self, prompt: str, cwd: Path, seconds: float, schema: str) -> tuple[dict, float, Optional[str]]:
        """切り替えの工程の AI の代わり。`switches` の向きを順に選ぶ。"""
        self.decided.append(prompt)
        return {"toward": self.switches.pop(0) if self.switches else "stay", "reason": "切り替えを決めた理由"}, 0.0, None

    def review(self, prompt: str, cwd: Path, step: object, schema: str) -> Review:
        self.calls.append("review")
        self.prompts.append(prompt)
        return Review(self.findings.pop(0) if self.findings else [], 0.125)

    def close_issue(self, number: int) -> None:
        self.calls.append("close")

    def drop_compose(self, worktree: Path) -> list[str]:
        self.dropped.append((worktree, worktree.exists()))
        return []

    def create_pr(self, branch: str, base: str, title: str, body: str) -> int:
        self.calls.append("pr")
        self.bases.append(base)
        self.bodies.append(body)
        number = branch.removeprefix("run/")
        assert (f"Refs #{number}" if self.unmet else f"Closes #{number}") in body
        return 70

    def merge(self, pr: int, head: str, checks: object, seconds: float, interval: float, method: Optional[str] = None) -> None:
        self.calls.append("merge")
        self.heads.append(head)
        self.methods.append(method)
        if self.merge_errors:
            raise self.merge_errors.pop(0)


class TestsFirst(Fake):
    """テストを先に書く工程ではテストだけを、設計を書く工程では何も変えない AI。"""

    __test__ = False

    def ask(self, prompt: str, worktree: Path, seconds: float, env: Optional[dict] = None) -> Answer:
        before = (worktree / "a.txt").read_text()
        answer = super().ask(prompt, worktree, seconds, env)
        if "受け入れ条件を写したテストだけ" in prompt:
            (worktree / "a.txt").write_text(before)
            (worktree / "test_a.txt").write_text("テスト\n")
        return answer


def drive(main: Path, outside: Fake, number: int = 7) -> dict:
    folder = main / ".ndf/run"
    folder.mkdir(exist_ok=True)
    job = flow.Job.open(number, folder, main, outside)
    flow.drive(job, flow.load("prototype"), steps.ACTIONS)
    return job.data


def test_最後まで通る(repo: Path) -> None:
    outside = Fake(repo)
    data = drive(repo, outside)
    assert (data["status"], data["pr"]) == ("done", 70)
    assert outside.calls == ["ask", "check", "pr", "merge", "close"]  # 文書の一式が無いので、文書の AI は呼ばない
    assert data["docs"] == "文書の一式が無い"
    assert "本文 {そのまま}" in outside.prompts[0]
    assert not Path(data["worktree"]).exists()
    assert outside.dropped == [(Path(data["worktree"]), True)]  # 作業場所を消す前に compose の環境を消す


def test_作業場所の依存の用意と_AI_と検査へ_リポジトリごとの_compose_のプロジェクト名を渡す(repo: Path, tmp_path: Path) -> None:
    seen = tmp_path / "seen"
    (repo / ".ndf/worktree.json").write_text(json.dumps({"version": 1, "deps": {"run": [f'echo "$COMPOSE_PROJECT_NAME" > {seen}']}}))
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "deps")
    git(repo, "push")
    outside = Fake(repo)
    assert drive(repo, outside, number=84)["status"] == "done"
    assert seen.read_text() == "r-run-84\n"  # 依存の用意
    assert outside.envs == [{"COMPOSE_PROJECT_NAME": "r-run-84"}] * 2  # AI と検査


def test_作業場所の_compose_のプロジェクト名は_リポジトリが決めていればそれを使う(repo: Path) -> None:
    (repo / "compose.yaml").write_text("name: mine\nservices: {}\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "compose")
    git(repo, "push")
    outside = Fake(repo)
    drive(repo, outside)
    assert outside.envs == [{}, {}]


def test_満たしていない受け入れ条件があれば_マージしても_Issue_を閉じず_items_に残りを出す(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from ndf.domains.run import advance
    from ndf.domains.run import cli as run_cli

    outside = Fake(repo)
    outside.unmet = ("見直しの表を Issue に残す",)
    monkeypatch.chdir(repo)
    monkeypatch.setattr(advance, "Outside", lambda main, name, tools, account=None: outside)
    monkeypatch.setattr(run_cli.git.Git, "remote_repo", lambda self: "o/r")
    monkeypatch.setattr(run_cli.github, "client", lambda: None)
    monkeypatch.setattr(run_cli.github, "GitHub", lambda *_: Hub({}))
    _with_phase(repo, "initial")
    assert run_cli.main(["7"]) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    item = out["items"][0]
    assert (out["status"], item["result"], item["unmet"], out["metrics"]["partial"]) == ("ok", "partial", ["見直しの表を Issue に残す"], 1)
    assert "merge" in outside.calls and "close" not in outside.calls
    assert "Closes" not in outside.bodies[0] and "- 見直しの表を Issue に残す" in outside.bodies[0]


def _with_phase(main: Path, phase: str, branch: str = "main") -> None:
    """フェーズをメインディレクトリでコミットし、宛て先のブランチ `branch` へ push する（`ndf run` は宛て先の設定を読む）。"""
    path = main / ".ndf/project.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "phase": phase}))
    git(main, "commit", "-qam", f"フェーズ {phase}")
    git(main, "push", "-q", "origin", f"HEAD:refs/heads/{branch}")


def test_宛て先のブランチにだけ_initial_があればメインディレクトリが古くても_prototype_を通る(repo: Path, tmp_path: Path) -> None:
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", str(tmp_path / "origin.git"), str(other))
    _with_phase(other, "initial")  # メインディレクトリは取得せず、宛て先より古いまま
    assert "phase" not in json.loads((repo / ".ndf/project.json").read_text())
    outside = Fake(repo)
    data = run_with_mode(repo, outside)
    assert (data["status"], data["mode"], data["mode_reason"]) == ("done", "prototype", "フェーズが初期開発")
    assert "mode" not in outside.calls


def test_メインディレクトリにだけ_initial_があっても宛て先の設定に従い_AI_がモードを選ぶ(repo: Path) -> None:
    path = repo / ".ndf/project.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "phase": "initial"}))  # コミットせず、宛て先には無い
    outside = Fake(repo)
    data = run_with_mode(repo, outside)
    assert (outside.calls[0], data["mode_reason"]) == ("mode", "選んだ理由")


def run_with_mode(main: Path, outside: Fake, number: int = 7) -> dict:
    folder = main / ".ndf/run"
    folder.mkdir(exist_ok=True)
    job = flow.Job.open(number, folder, main, outside)
    flow.run(job, steps.choose_mode, steps.ACTIONS)
    return job.data


def approved_at(main: Path, outside: Fake, step: str, number: int = 7) -> dict:
    """承認の工程 `step` で止まった所を承認して、続きから進める。"""
    job = flow.Job.open(number, main / ".ndf/run", main, outside)
    assert (job.data["status"], job.data["step"]) == ("waiting", step), job.data.get("reason")
    flow.answer(job, True)
    return run_with_mode(main, outside, number)


def test_初期開発のフェーズは_AI_に聞かず_prototype_を通る(repo: Path) -> None:
    _with_phase(repo, "initial")
    outside = Fake(repo)
    data = run_with_mode(repo, outside)
    assert (data["status"], data["mode"]) == ("done", "prototype")
    assert outside.calls[0] == "ask" and "テストは後からでもよい" in outside.prompts[0]
    assert data["times"][0]["step"] == "mode"
    assert "Mode: prototype（フェーズが初期開発）" in outside.bodies[0]


@pytest.mark.parametrize(
    ("issue", "mode", "rule"),
    [
        ({"title": "文言を直す", "body": "画面の文言だけを変える"}, "light", "振る舞いもプログラムの構造も変えない"),
    ],
)
def test_立ち上げのフェーズは_AI_が選んだモードの工程を通り_記録と_PR_に残す(repo: Path, issue: dict, mode: str, rule: str) -> None:
    _with_phase(repo, "early")
    outside = Fake(repo)
    outside.issue_text = issue
    run_with_mode(repo, outside)
    data = approved_at(repo, outside, "approve_merge")
    assert (data["status"], data["mode"], data["mode_files"]) == ("done", mode, ["a.txt"])
    assert outside.calls == ["mode", "ask", "check", "review", "pr", "merge", "close"]
    assert issue["body"] in outside.prompts[0] and rule in outside.prompts[1]
    assert f"Mode: {mode}（選んだ理由）" in outside.bodies[0]
    assert "Review: 1 回（指摘を直した 0 回）。指摘は無い" in outside.bodies[0]
    assert data["usd"] == 0.875
    again = Fake(repo)
    run_with_mode(repo, again)
    assert again.calls == []  # 終わった Issue はモードも決め直さない


FEATURE = {"title": "機能を足す", "body": "一覧に絞り込みを足す"}


def _log(tree: str) -> list[str]:
    """作業場所のコミットごとに変えたファイル（新しい順。マージ先にあるものを除く）。"""
    return git(Path(tree), "log", "--name-only", "--format=%x00", "origin/main..HEAD").split("\0")[1:]


@pytest.mark.parametrize("mode", ["standard", "strict"])
def test_テスト_実装_設計_レビューの順に進み_本番へのマージの承認で_1_回だけ止まる(repo: Path, mode: str) -> None:
    _with_phase(repo, "early")
    outside = TestsFirst(repo)
    outside.issue_text = FEATURE
    if mode == "strict":
        _strict(outside)
    data = run_with_mode(repo, outside)
    assert (data["status"], data["mode"], data["step"]) == ("waiting", mode, "approve_merge")
    assert [t["step"] for t in data["times"]][:7] == ["mode", "prepare", "write_tests", "build", "switch_build", "write_design", "check"]
    assert [c for c in outside.calls if c != "mode"] == ["ask", "ask", "ask", "check", "review", "pr"]
    tests, build, design = [p for p in outside.prompts if "Issue #7" in p and "モードを" not in p][:3]
    assert "受け入れ条件を写したテストだけ" in tests and "先に書いてある受け入れ条件のテストを通す" in build
    assert "決めたこと・捨てた案・前提" in design and FEATURE["body"] in design
    review = outside.prompts[-1]
    assert "+テスト" in review and ("設計も見る" in review) == (mode == "strict")  # 先にコミットしたテストもレビューの差分に載る
    data = approved_at(repo, outside, "approve_merge")
    assert (data["status"], [a["step"] for a in data["approvals"]]) == ("done", ["approve_merge"])


def test_テストは実装より前のコミットにあり_記録から順序を確かめられる(repo: Path) -> None:
    _with_phase(repo, "early")
    outside = TestsFirst(repo)
    outside.issue_text = FEATURE
    data = run_with_mode(repo, outside)
    assert [c.split() for c in _log(data["worktree"])] == [["a.txt"], ["test_a.txt"]]  # 新しい順: 実装、その前にテスト
    first = git(Path(data["worktree"]), "rev-parse", "HEAD~1").strip()
    assert data["test_commit"] == {"commit": first, "files": ["test_a.txt"]}
    assert data["approval"]["verification"]["test_commit"] == {"state": "known", "commit": first, "files": ["test_a.txt"]}


def test_commit_の_hook_がテストだけのコミットを断ったら_迂回せず理由を承認の材料に出す(repo: Path) -> None:
    _with_phase(repo, "early")
    hook = repo / ".git/hooks/pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\ngit diff --cached --name-only | grep -q '^a.txt$' || { echo テストが落ちる; exit 1; }\n")
    hook.chmod(0o755)
    outside = TestsFirst(repo)
    outside.issue_text = FEATURE
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"]) == ("waiting", "approve_merge")
    assert [c.split() for c in _log(data["worktree"])] == [["a.txt", "test_a.txt"]]
    got = data["approval"]["verification"]["test_commit"]
    assert got["state"] == "unavailable" and "テストが落ちる" in got["reason"]
    assert any(r.startswith("テストの順序: ") for r in data["approval"]["risks"])


def test_却下すると理由を渡して実装からやり直し_設計とレビューもやり直して承認で止まる(repo: Path) -> None:
    _with_phase(repo, "early")
    outside = Fake(repo)
    outside.unmet = ("上限",)
    run_with_mode(repo, outside)
    outside = Fake(repo)
    outside.findings = [[MAJOR], []]
    flow.answer(flow.Job.open(7, repo / ".ndf/run", repo, outside), False, "危険が書かれていない")
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"]) == ("waiting", "approve_merge")
    assert outside.calls == ["ask", "ask", "check", "review", "ask", "check", "review"]  # 実装 → 設計 → レビュー → 直し。PR は同じ
    assert "却下された" in outside.prompts[0] and "危険が書かれていない" in outside.prompts[0]
    assert "無し（1 回目のレビュー）" in outside.prompts[2] and "1 回目の指摘" not in outside.prompts[2]
    assert (data["approvals"][0]["reason"], data["feedback"], data["unmet"]) == ("危険が書かれていない", None, [])
    review = data["approval"]["verification"]["review"]
    assert (review["rounds"], review["fixes"], review["findings"][0]["handed_to_fix"]) == (3, 1, True)


def test_文書の一式があれば_実物から書く設計に変えたファイルの章と共通の文書を渡す(repo: Path) -> None:
    detail = repo / "docs/app/detail"
    detail.mkdir(parents=True)
    for name, covers in {"a": ["a.txt"], "other": ["lib/**"]}.items():
        (detail / f"{name}.md").write_text(f"---\ncovers: {json.dumps(covers)}\n---\n# {name}\n")
    (repo / "docs/app/requirements.md").write_text("# 要求\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "文書")
    git(repo, "push")
    _with_phase(repo, "early")
    outside = Fake(repo)
    _strict(outside)
    written = outside.ask

    def ask(prompt: str, worktree: Path, seconds: float, env: Optional[dict] = None) -> Answer:
        if "設計と仕様の変化の説明" in prompt:
            (worktree / "docs/app/detail/a.md").write_text("# a\n決めたこと\n")
        return written(prompt, worktree, seconds, env)

    outside.ask = ask  # type: ignore[method-assign]
    data = run_with_mode(repo, outside)
    prompt = outside.prompts[2]  # テスト・実装・設計
    assert "- docs/app/detail/a.md（変えたファイル: a.txt）" in prompt and "- docs/app/requirements.md" in prompt
    assert "other.md" not in prompt and "要求定義書・設計書・詳細設計書" in prompt
    assert data["approval"]["design"] == {"state": "known", "summary": "要約", "files": ["docs/app/detail/a.md"]}


def test_承認を待っていない_Issue_へ回答を渡せない(repo: Path) -> None:
    job = flow.Job.open(7, repo / ".ndf", repo, Fake(repo))
    with pytest.raises(flow.NotWaiting):
        flow.answer(job, True)


def test_モードを決められなければ_mode_の工程で止まり_再実行で決め直す(repo: Path) -> None:
    _with_phase(repo, "early")
    outside = Fake(repo)

    def broken(*args: object) -> Mode:
        raise Failed("AI の呼び出しに失敗した")

    outside.pick_mode = broken  # type: ignore[method-assign]
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"], "mode" in data) == ("stopped", "mode", False)
    assert run_with_mode(repo, Fake(repo))["mode"] == "standard"


MAJOR = {"severity": "major", "aspect": "public_contract", "path": "a.txt", "line": 1, "body": "引数の形が変わる"}
MINOR = {"severity": "minor", "aspect": "external_exposure", "path": "a.txt", "line": None, "body": "気になる"}


def test_standard_はレビューの指摘を直して検査から進め直し_PR_に結果と直した回数を残す(repo: Path) -> None:
    _with_phase(repo, "early")
    outside = Fake(repo)
    outside.issue_text = {"title": "機能を足す", "body": "一覧に絞り込みを足す"}
    outside.findings = [[MAJOR, MINOR], [MINOR]]
    run_with_mode(repo, outside)
    data = approved_at(repo, outside, "approve_merge")
    assert (data["status"], data["mode"]) == ("done", "standard")
    assert outside.calls == ["mode", "ask", "ask", "ask", "check", "review", "ask", "check", "review", "pr", "merge", "close"]
    assert "引数の形が変わる" in outside.prompts[5] and "気になる" not in outside.prompts[5]  # 直すのは must の重要度だけ
    assert "指針 3" not in outside.prompts[4] and "読みやすさ" in outside.prompts[4]
    assert (data["reviews"], data["review_fixes"], data["repairs"]) == (2, 1, 1)
    shown = (
        "指摘:\n- [major] a.txt:1（public_contract）引数の形が変わる（1 回目）\n- [minor] a.txt（external_exposure）気になる（1 回目）\n"
    )
    assert f"Review: 2 回（指摘を直した 1 回）。{shown}- [minor] a.txt（external_exposure）気になる（2 回目）" in outside.bodies[0]


def test_2_回目のレビューには_1_回目の指摘と直した差分を渡す(repo: Path) -> None:
    _with_phase(repo, "early")
    outside = Fake(repo)
    outside.issue_text = {"title": "機能を足す", "body": "一覧に絞り込みを足す"}
    outside.findings = [[MAJOR, MINOR], []]
    run_with_mode(repo, outside)
    first, second = outside.prompts[4], outside.prompts[6]  # mode・テスト・実装・設計・レビュー・直し・レビュー
    assert "無し（1 回目のレビュー）" in first and "+4" in first
    assert "1 回目の指摘:\n- [major] a.txt:1（public_contract）引数の形が変わる\n- [minor]" in second
    assert "-4\n+6" in second  # 直しの AI が a.txt を 4 から 6 へ変えた差分


def test_レビューの_AI_が作業場所を変えたら変更を捨てて止まる(repo: Path) -> None:
    _with_phase(repo, "early")
    outside = Fake(repo)
    outside.issue_text = {"title": "文言を直す", "body": "画面の文言だけを変える"}

    def scribble(prompt: str, cwd: Path, step: object, schema: str) -> Review:
        outside.calls.append("review")
        (cwd / "a.txt").write_text("書き換えた\n")
        (cwd / "new.txt").write_text("足した\n")
        return Review([], 0.125)

    outside.review = scribble  # type: ignore[method-assign]
    data = run_with_mode(repo, outside)
    tree = Path(data["worktree"])
    assert (data["status"], data["step"]) == ("stopped", "review") and "変更を捨てて止まった" in data["reason"]
    assert (tree / "a.txt").read_text() == "2\n" and not (tree / "new.txt").exists()
    assert "pr" not in outside.calls


def test_レビューの_AI_は読むだけの_Tool_で作業場所へ閉じ込めて起動する(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from ndf.adapters import claude

    seen: list[list[str]] = []

    def fake_call(args: list[str], prompt: str, seconds: float, cwd: Path, options: object) -> object:
        seen.append(args)
        return type("Reply", (), {"ok": True, "answer": {"findings": []}, "cost": 0.1, "raw": "", "error": None})()

    monkeypatch.setattr(claude, "call_claude", fake_call)
    Outside(tmp_path, "o/r", "Read,Edit,Write,Bash").review("p", tmp_path, {"seconds": 1}, "workflow/run/review.schema.json")
    args = seen[0]
    assert args[args.index("--tools") + 1] == "Read,Grep,Glob" and args[args.index("--allowed-tools") + 1] == "Read,Grep,Glob"
    assert "--restricted" in args and "acceptEdits" not in args and args[args.index("--add-dir") + 1] == str(tmp_path)


def test_秘密に見える値を含む指摘は_PR_の本文で伏せ字になる(repo: Path) -> None:
    _with_phase(repo, "initial")
    outside = Fake(repo)
    token = "ghp_" + "a1B2c3D4e5F6g7H8i9J0"
    outside.findings = [[{**MINOR, "body": f"ログに {token} が出る"}]]
    folder = repo / ".ndf/run"
    folder.mkdir()
    job = flow.Job.open(7, folder, repo, outside)
    flow.drive(job, flow.load("light"), steps.ACTIONS)
    assert token not in outside.bodies[0] and "指摘:\n（伏せた）\n" in outside.bodies[0]


def test_上限まで指摘が残れば初期開発の外では止まり_再実行で_PR_に残して進む(repo: Path) -> None:
    _with_phase(repo, "early")
    outside = Fake(repo)
    outside.issue_text = {"title": "機能を足す", "body": "本文"}
    outside.findings = [[MAJOR], [MAJOR]]
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"], data["reviews"]) == ("stopped", "review", 2)
    assert "2 回レビューしても直すべき指摘が 1 件残った" in data["reason"] and "引数の形が変わる" in data["reason"]
    again = Fake(repo)
    assert run_with_mode(repo, again)["step"] == "approve_merge"
    assert approved_at(repo, again, "approve_merge")["status"] == "done"
    assert again.calls == ["pr", "merge", "close"]
    assert "- [major] a.txt:1（public_contract）引数の形が変わる" in again.bodies[0]


def _strict(outside: Fake) -> None:
    outside.pick_mode = lambda *args: Mode("strict", ["a.txt"], "公開したコントラクトを変える", 0.25)  # type: ignore[method-assign]


def test_初期開発のフェーズでは上限まで残った指摘を_PR_に残して進む(repo: Path) -> None:
    _with_phase(repo, "initial")
    outside = Fake(repo)
    outside.findings = [[MAJOR]]
    folder = repo / ".ndf/run"
    folder.mkdir()
    job = flow.Job.open(7, folder, repo, outside)
    flow.drive(job, flow.load("light"), steps.ACTIONS)  # light はレビューを 1 回だけ行う
    assert job.data["status"] == "done"
    assert outside.calls == ["ask", "check", "review", "pr", "merge", "close"]
    assert "Review: 1 回（指摘を直した 0 回）。指摘:\n- [major]" in outside.bodies[0]


def test_検査の失敗は_AI_が直し_上限で止まる(repo: Path) -> None:
    outside = Fake(repo)
    outside.failing = 99
    data = drive(repo, outside)
    assert (data["status"], data["step"]) == ("stopped", "check")
    assert outside.calls == ["ask", "check"] * 4
    assert "だめな所" in outside.prompts[1]
    assert outside.dropped == []  # 途中で止まった Issue の環境は再開に使うので残す


def test_もう一度実行すると続きから進む(repo: Path) -> None:
    outside = Fake(repo)
    outside.merge_errors = [Failed("CI が終わらない")]
    assert drive(repo, outside)["step"] == "merge"
    again = Fake(repo)
    assert drive(repo, again)["status"] == "done"
    assert again.calls == ["merge", "close"]


def test_マージ先との衝突は_AI_が直してからマージする(repo: Path, tmp_path: Path) -> None:
    outside = Fake(repo)
    other = tmp_path / "other"
    git(tmp_path, "clone", str(tmp_path / "origin.git"), str(other))

    def moved(*args: object, **kwargs: object) -> Answer:
        if not outside.prompts:  # 実装の間に、マージ先の同じ行が変わる
            (other / "a.txt").write_text("other\n")
            git(other, "commit", "-am", "別の変更")
            git(other, "push")
        return Fake.ask(outside, *args, **kwargs)  # type: ignore[arg-type]

    outside.ask = moved  # type: ignore[method-assign]
    outside.merge_errors = [Behind("衝突")]
    assert drive(repo, outside)["status"] == "done"
    assert outside.calls == ["ask", "check", "pr", "merge", "ask", "check", "merge", "close"]
    assert git(tmp_path / "origin.git", "log", "--format=%s", "main").splitlines() == ["別の変更", "始め"]


@pytest.mark.parametrize(
    ("failing", "states", "repairs"),
    [(1, ["done"], 1), (4, ["stopped", "done"], 3)],  # 直しの上限で止まっても、次の実行が検査から続けて push する
)
def test_衝突なくマージ先をマージした後の検査の落ちは_push_の前に_AI_が直す(
    repo: Path, tmp_path: Path, failing: int, states: list[str], repairs: int
) -> None:
    origin, other = tmp_path / "origin.git", tmp_path / "other"
    git(tmp_path, "clone", str(origin), str(other))
    pushed: list[list[str]] = []  # 検査のコマンドを流した時点で push 済みのブランチのファイル

    class Moving(Fake):
        def command(self, *args: Any, **kwargs: Any) -> Optional[str]:
            if "pr" in self.calls:
                pushed.append(git(origin, "ls-tree", "--name-only", "run/7").split())
            return super().command(*args, **kwargs)

        def merge(self, *args: Any, **kwargs: Any) -> None:
            if "merge" not in self.calls:  # CI を待つ間に、マージ先へ別のファイルが入る
                (other / "b.txt").write_text("other\n")
                git(other, "add", "-A")
                git(other, "commit", "-m", "別の変更")
                git(other, "push")
                self.failing = failing
                self.merge_errors = [Behind("遅れている")]
            super().merge(*args, **kwargs)

    outside = Moving(repo)
    runs = [drive(repo, outside) for _ in states]
    assert [d["status"] for d in runs] == states
    assert (runs[-1]["repairs"], runs[-1]["conflicts"]) == (repairs, 0)
    assert outside.calls[:6] == ["ask", "check", "pr", "merge", "check", "ask"] and outside.calls[-3:] == ["check", "merge", "close"]
    assert outside.calls.count("merge") == 2
    assert "だめな所" in outside.prompts[1]
    assert not any("b.txt" in files for files in pushed)  # どの検査も、マージ先の変更を push する前に流す


def test_マージキューへの追加が衝突で断られたら_マージ先をマージして衝突を解く(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ndf.adapters import github, github_queue

    origin, other = tmp_path / "origin.git", tmp_path / "other"
    git(tmp_path, "clone", str(origin), str(other))
    states = iter(["unknown", "dirty"])  # 断りの直後は、GitHub がまだ衝突を計算している
    monkeypatch.setattr(github_queue, "pause", lambda seconds: None)

    class Hub(github.GitHub):
        """REST のマージを 405 で断り、1 回目の追加を衝突で断る GitHub。2 回目の追加は受け、すぐにマージする。"""

        adds = 0

        def pull(self, number: int, timeout: Optional[float] = None) -> Pull:
            state = next(states, "clean") if self.adds == 1 else "clean"
            head = git(origin, "rev-parse", "run/7").strip()
            return Pull(number, "open", self.adds == 2, head, "run/7", "main", "", state, "octocat", "OWNER")

        def in_merge_queue(self, number: int) -> bool:
            return False

        def allowed_merge_methods(self, branch: str) -> tuple[str, ...]:
            return ("merge",)

        def rest(self, *args: object, **kwargs: object) -> object:
            raise github.GitHubError("merge queue", status=405)

        def graphql(self, query: str, variables: dict, every_error: bool = False) -> dict:
            if "enqueuePullRequest" not in query:
                return {"repository": {"pullRequest": {"id": "PR", "isMergeQueueEnabled": True, "isInMergeQueue": False}}}
            self.adds += 1
            if self.adds == 1:
                raise github.GitHubError("GraphQL の誤り: Pull request has merge conflicts and Pull request not in mergeable state")
            return {"enqueuePullRequest": {}}

    class Queued(Fake):
        hub = Hub("o/r", github.client(auth="t"))

        def _hub(self) -> github.GitHub:
            return self.hub

        def merge(self, pr: int, *args: Any, **kwargs: Any) -> None:
            self.calls.append("merge")
            if self.hub.adds == 0:  # CI を待つ間に、マージ先の同じ行が変わる
                (other / "a.txt").write_text("other\n")
                git(other, "commit", "-am", "別の変更")
                git(other, "push")
            Outside.merge(self, pr, *args, **kwargs)

    outside = Queued(repo)
    data = drive(repo, outside)
    assert (data["status"], data["conflicts"]) == ("done", 1)
    assert outside.calls == ["ask", "check", "pr", "merge", "ask", "check", "merge", "close"]


def test_衝突は直す回数と別に数え_文書の_AI_をやり直さない(repo: Path) -> None:
    outside, failures = Fake(repo), [Conflict("衝突", "a.txt")] * 4 + [Failed("CI", "ログ")] * 3
    workflow = flow.load("prototype")
    actions = dict(steps.ACTIONS)

    def merge(job: flow.Job, step: object, failure: object) -> None:
        outside.calls.append("merge")
        if failures:
            raise failures.pop(0)

    actions["merge"] = merge
    folder = repo / ".ndf/run"
    folder.mkdir()
    job = flow.Job.open(7, folder, repo, outside)
    flow.drive(job, workflow, actions)
    assert job.data["status"] == "done"  # 衝突 4 回と CI 3 回は、どちらも上限（5 回・3 回）の内
    assert (job.data["repairs"], [t["step"] for t in job.data["times"]].count("resolve")) == (3, 4)
    assert "docs" not in [t["step"] for t in job.data["times"]][3:]  # 直した後は check から進め、文書をやり直さない


def test_設定の_base_から作業ブランチを作り_そこへ_PR_を出す(repo: Path, tmp_path: Path) -> None:
    project = json.loads((repo / ".ndf/project.json").read_text())
    project["branch_strategy"] = section("web-develop")  # branches.base が develop
    (repo / ".ndf/project.json").write_text(json.dumps(project))
    git(repo, "commit", "-qam", "develop の始め")
    git(repo, "push", "-q", "origin", "HEAD:refs/heads/develop")
    outside = Fake(repo)
    outside.merge_errors = [Failed("止める")]
    data = drive(repo, outside)
    assert (data["base"], outside.bases) == ("develop", ["develop"])
    assert git(tmp_path / "origin.git", "log", "--format=%s", "run/7").splitlines()[1:] == ["develop の始め", "始め"]


@pytest.mark.parametrize("commit", ["merge", "squash", "rebase"])
def test_設定の_merge_commit_の方式でマージする(repo: Path, commit: str) -> None:
    project = json.loads((repo / ".ndf/project.json").read_text())
    project["branch_strategy"] = section("web-develop")
    project["branch_strategy"]["merge"]["commit"] = commit
    (repo / ".ndf/project.json").write_text(json.dumps(project))
    git(repo, "commit", "-qam", "develop の始め")
    git(repo, "push", "-q", "origin", "HEAD:refs/heads/develop")
    outside = Fake(repo)
    assert drive(repo, outside)["status"] == "done"
    assert outside.methods == [commit]


def test_ブランチ戦略の設定が無ければ方式を渡さず既定の順で選ばせる(repo: Path) -> None:
    outside = Fake(repo)
    assert drive(repo, outside)["status"] == "done"
    assert outside.methods == [None]


def test_変えたファイルから書き直す章を決めて_AI_に渡す(repo: Path) -> None:
    detail = repo / "docs/app/detail"
    detail.mkdir(parents=True)
    for name, covers in {"one": ["src/**"], "two": ["src/both.py"], "other": ["lib/**"]}.items():
        (detail / f"{name}.md").write_text(f"---\ncovers: {json.dumps(covers)}\n---\n# {name}\n")
    (repo / "docs/app/design.md").write_text("# 設計\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "文書")
    git(repo, "push")
    outside, bodies = Fake(repo), []

    def ask(prompt: str, worktree: Path, seconds: float, env: Optional[dict] = None) -> Answer:
        (worktree / "src/deep").mkdir(parents=True, exist_ok=True)
        (worktree / "src/deep/x.py").write_text("1\n")
        (worktree / "src/both.py").write_text("1\n")
        if outside.prompts:
            (worktree / "docs/app/detail/one.md").write_text("直した\n")
        return Fake.ask(outside, prompt, worktree, seconds)

    def create_pr(branch: str, base: str, title: str, body: str) -> int:
        bodies.append(body)
        return 70

    outside.ask, outside.create_pr = ask, create_pr  # type: ignore[method-assign]
    data = drive(repo, outside)
    assert (data["status"], data["docs"]) == ("done", "docs/app/detail/one.md")
    assert "docs/app/detail/one.md" in bodies[0]
    prompt = outside.prompts[1]
    assert "- docs/app/detail/one.md（変えたファイル: src/both.py, src/deep/x.py）" in prompt
    assert "- docs/app/design.md" in prompt and "other.md" not in prompt
    assert "- a.txt\n" in prompt  # 漏れ
    assert "- src/both.py: docs/app/detail/one.md, docs/app/detail/two.md" in prompt  # 重なり


class Hub:
    """片付けが読む PR（head のブランチ → PR）。"""

    def __init__(self, pulls: dict[str, list[Pull]]):
        self.pulls = pulls

    def pulls_by_head(self, branches: Iterable[str]) -> dict[str, list[Pull]]:
        return {b: self.pulls[b] if b in self.pulls else [] for b in branches}


def _merged_tree(main: Path, branch: str) -> tuple[Path, Pull]:
    """push 済みのコミットを持つ worktree と、それをマージした PR。"""
    tree = main / ".worktrees" / branch
    git(main, "worktree", "add", "-q", "-b", branch, str(tree))
    (tree / f"{branch.replace('/', '-')}.txt").write_text("x\n")
    git(tree, "add", "-A")
    git(tree, "commit", "-m", branch)
    git(tree, "push", "-q", "origin", branch)
    head = git(tree, "rev-parse", "HEAD").strip()
    return tree, Pull(1, "closed", True, head, branch, "main", "", "clean", "u", "MEMBER", closed_at="2026-12-01T00:00:00Z")


def test_下書きを_AI_に渡して一式へ写させ_同じ_PR_で消す(repo: Path) -> None:
    detail = repo / "docs/app/detail"
    detail.mkdir(parents=True)
    (detail / "one.md").write_text('---\ncovers: ["src/**"]\n---\n# one\n')
    for path in ("issues/7/requirements.md", "issues/7-8/design.md", "issues/70/design.md"):
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text("使用量ログを残す\n")
    (repo / ".ndf/glossary.json").write_text(json.dumps({"source": "glossary.json", "document": "docs/words.md"}))
    terms = [{"context": "c", "term": "使用量ログ", "meaning": "m", "pending_source": "issues/7/requirements.md"}]
    (repo / "glossary.json").write_text(json.dumps({"contexts": [{"id": "c", "name": "c"}], "terms": terms}, ensure_ascii=False))
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "下書き")
    git(repo, "push")
    outside = Fake(repo)

    def ask(prompt: str, worktree: Path, seconds: float, env: Optional[dict] = None) -> Answer:
        if outside.prompts:  # 文書の工程: 下書きの決まったことを一式へ写す
            (worktree / "docs/app/detail/one.md").write_text("# one\n使用量ログを残す\n")
        return Fake.ask(outside, prompt, worktree, seconds)

    folder = repo / ".ndf/run"
    folder.mkdir(exist_ok=True)
    job = flow.Job.open(7, folder, repo, outside)
    shown: dict[str, str] = {}

    def create_pr(branch: str, base: str, title: str, body: str) -> int:  # PR を出す時点のコミットの中身を残す
        worktree = Path(job.data["worktree"])
        shown["tracked"] = git(worktree, "ls-tree", "-r", "--name-only", "HEAD")
        shown["glossary"] = git(worktree, "show", "HEAD:glossary.json")
        return 70

    outside.ask, outside.create_pr = ask, create_pr  # type: ignore[method-assign]
    flow.drive(job, flow.load("prototype"), steps.ACTIONS)
    assert job.data["status"] == "done", job.data.get("reason")
    assert "- issues/7/requirements.md\n- issues/7-8/design.md\n" in outside.prompts[1]
    assert "issues/70" not in outside.prompts[1]
    tracked = shown["tracked"].splitlines()
    assert "docs/app/detail/one.md" in tracked and "docs/words.md" in tracked
    assert [p for p in tracked if p.startswith("issues/")] == ["issues/70/design.md"]  # 別の Issue の下書きは残す
    glossary = json.loads(shown["glossary"])
    assert glossary["terms"][0]["source"] == "docs/app/detail/one.md" and "pending_source" not in glossary["terms"][0]


def test_サブコマンドは始めに片付けてから進め_結果_JSON_で_ok_を返す(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from ndf.domains.run import advance
    from ndf.domains.run import cli as run_cli

    done, done_pull = _merged_tree(repo, "feat/a")
    (done / "notes.txt").write_text("退避する\n")
    dirty, dirty_pull = _merged_tree(repo, "feat/d")
    (dirty / "feat-d.txt").write_text("直しかけ\n")
    git(repo, "fetch", "-q", "origin")
    monkeypatch.chdir(repo)
    monkeypatch.setattr(advance, "Outside", lambda main, name, tools, account=None: Fake(main))
    monkeypatch.setattr(run_cli.git.Git, "remote_repo", lambda self: "o/r")
    monkeypatch.setattr(run_cli.github, "client", lambda: None)
    monkeypatch.setattr(run_cli.github, "GitHub", lambda *_: Hub({"feat/a": [done_pull], "feat/d": [dirty_pull]}))
    _with_phase(repo, "initial")
    assert run_cli.main(["7"]) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert (out["status"], out["items"][0]["pr"]) == ("ok", 70)
    assert not done.exists() and "feat/a" not in git(repo, "branch", "--list", "feat/*")
    assert list((repo / ".ndf/var/worktree-trash").glob("*/notes.txt"))  # 追跡していないファイルは退避先にある
    assert dirty.exists() and any(str(dirty) in w and "未コミットの変更" in w for w in out["warnings"])


def test_concurrency_の数だけ_Issue_を同時に進め_lanes_は断る(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import threading

    from ndf.domains.run import advance
    from ndf.domains.run import cli as run_cli

    args = run_cli._parser().parse_args(["7", "8", "--concurrency", "2"])
    assert (args.issues, args.concurrency) == ([7, 8], 2)
    with pytest.raises(SystemExit):
        run_cli._parser().parse_args(["7", "--lanes", "2"])
    met = threading.Barrier(2, timeout=10)  # 2 件が同時に動いていなければ待ちが切れて失敗する
    reached: list[int] = []
    monkeypatch.setattr(advance, "Outside", lambda main, name, tools, account=None: Fake(main))
    monkeypatch.setattr(run_cli.git.Git, "remote_repo", lambda self: "o/r")
    monkeypatch.setattr(run_cli.flow, "run", lambda job, *_: (met.wait(), reached.append(job.number)))
    advance.run_all(args.issues, args.concurrency, repo)
    assert sorted(reached) == [7, 8]


def test_サブコマンドは承認で止まって材料を返し_approve_で続きから進む(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from ndf.domains.run import advance
    from ndf.domains.run import cli as run_cli

    _with_phase(repo, "early")
    monkeypatch.chdir(repo)
    monkeypatch.setattr(advance, "Outside", lambda main, name, tools, account=None: Fake(main))
    monkeypatch.setattr(run_cli.git.Git, "remote_repo", lambda self: "o/r")
    monkeypatch.setattr(run_cli.github, "client", lambda: None)
    monkeypatch.setattr(run_cli.github, "GitHub", lambda *_: Hub({}))
    assert run_cli.main(["7"]) != 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    item = out["items"][0]
    assert (out["status"], item["result"], item["step"], item["approval"]["what"]) == (
        "stopped",
        "waiting",
        "approve_merge",
        "本番へのマージ",
    )
    assert "利用者が回答した後にだけ --approve" in out["cause"]["detail"]  # 会話の AI がうっかり承認しない
    assert run_cli.main(["7", "--approve"]) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert (out["status"], out["items"][0]["pr"]) == ("ok", 70)
    with pytest.raises(SystemExit):
        run_cli.main(["7", "--reject", "遅い"])  # 終わった Issue は承認を待っていない


def test_工程の時刻を残し_2_件の時間と費用を集計して出す(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from ndf.domains.run import cli as run_cli

    first = Fake(repo)
    first.failing = 1  # 1 回直す
    data = drive(repo, first, 7)
    assert [t["step"] for t in data["times"]] == ["prepare", "build", "docs", "check", "fix", "check", "pr", "merge", "deploy", "close"]
    assert [t["ok"] for t in data["times"] if t["step"] == "check"] == [False, True]
    assert data["repairs"] == 1
    second = Fake(repo)
    second.summary = "不具合を直した\n\nCaused-by: #7\n"
    drive(repo, second, 8)
    monkeypatch.chdir(repo)
    assert run_cli.main(["--report"]) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    items = {i["name"]: i for i in out["items"]}
    assert set(items) == {"#7", "#8"}
    assert (items["#7"]["usd"], items["#7"]["repairs"], items["#8"]["usd"]) == (1.0, 1, 0.5)
    assert all(isinstance(i["lead_seconds"], int) and "merge" in i["steps"] for i in items.values())
    assert (out["metrics"]["merged"], out["metrics"]["usd_median"]) == (2, 0.75)
    assert (items["#7"]["causes"], items["#8"]["causes"]) == ([], [7])
    assert (out["metrics"]["rework"], out["metrics"]["rework_rate"]) == (1, 0.5)


def test_status_は記録から進み具合を出し_落ちたプロセスの記録を見分ける(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import os
    import socket

    from ndf.domains.run import cli as run_cli

    (repo / ".ndf/run").mkdir()
    job = flow.Job.open(7, repo / ".ndf/run", repo, Fake(repo))
    job.data.update(mode="prototype", mode_reason="フェーズが初期開発")  # モードを決める工程を飛ばす
    flow.run(job, steps.choose_mode, steps.ACTIONS)
    assert (job.data["status"], job.data["pid"], job.data["host"]) == ("done", os.getpid(), socket.gethostname())
    start = job.data["pid_start"]
    stopped = Fake(repo)
    stopped.merge_errors = [Failed("CI が終わらない")]
    drive(repo, stopped, 8)
    dead = subprocess.Popen(["true"])
    dead.wait()

    def put(number: int, **values: object) -> None:  # 記録の DB へ書く
        other = flow.Job.open(number, repo / ".ndf/run", repo, Fake(repo))
        other.data.update(values)
        flow.keep(other)

    for number, pid in ((9, os.getpid()), (10, dead.pid)):  # 流している途中と、プロセスが落ちて進んでいない記録
        times = [{"step": "prepare", "start": "2026-12-13T00:00:00+00:00", "end": None, "ok": False}]
        put(number, status="running", step="build", pid=pid, pid_start=start, host=socket.gethostname(), times=times)
    put(11, status="waiting", step="approve_merge", approval={"what": "本番へのマージ"})
    monkeypatch.chdir(repo)
    assert run_cli.main(["--status"]) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    items = {int(i["name"][1:]): i for i in out["items"]}
    assert {n: i["result"] for n, i in items.items()} == {7: "done", 8: "stopped", 9: "running", 10: "lost", 11: "waiting"}
    assert (items[11]["approval"]["what"], items[11]["started_at"]) == ("本番へのマージ", None)
    assert (items[7]["pr"], items[7]["usd"], items[8]["step"], items[8]["reason"]) == (70, 0.5, "merge", "CI が終わらない")
    assert (items[9]["step"], items[9]["started_at"]) == ("build", "2026-12-13T00:00:00+00:00")
    assert all(i["updated_at"] for i in items.values())
    assert (out["metrics"]["status_version"], out["metrics"]["issues"]) == (1, 5)
    assert run_cli.main(["--status", "8"]) == 0
    assert [i["name"] for i in json.loads(capsys.readouterr().out.strip().splitlines()[-1])["items"]] == ["#8"]


def test_status_は記録が無ければ空の一覧で_0_を返す(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from ndf.domains.run import cli as run_cli

    monkeypatch.chdir(repo)
    assert run_cli.main(["--status"]) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert (out["status"], out["items"], out["metrics"]["issues"]) == ("ok", [], 0)
    assert not (repo / ".ndf/run").exists()  # 読むだけで、保存先のフォルダを作らない


def test_原因の_PR_は行の先頭の_Caused_by_だけを読む() -> None:
    from ndf.domains.run import report

    assert report.causes("直した\nCaused-by: #12\nCaused-by: #34 \n本文の中の Caused-by: #56") == [12, 34]
    assert report.causes("") == []


def test_マージまで通っていない_Issue_は時間を出さない(repo: Path) -> None:
    from ndf.domains.run import report

    outside = Fake(repo)
    outside.merge_errors = [Failed("CI が終わらない")]
    row = report.row(drive(repo, outside), "merge")
    assert (row["lead_seconds"], row["result"]) == (None, "stopped")
    assert report.release_note([row], [70]) == ""


def test_push_の直後に古い_HEAD_が返っても_push_した_HEAD_でマージする(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from ndf.domains.run import outside as outside_mod

    reads = iter(["old", "old", "new"])
    merged: list[str] = []
    hub = SimpleNamespace(
        pull=lambda pr: SimpleNamespace(merged=False, head_sha=next(reads, "new")),
        in_merge_queue=lambda pr: False,
        merge=lambda pr, expect_head, method: (
            merged.append((expect_head, method)) or SimpleNamespace(merged=True, behind=False, kind="merged", detail="")
        ),
    )
    out = Outside(Path("."), "o/r", "Read")
    monkeypatch.setattr(out, "_hub", lambda: hub)
    monkeypatch.setattr(out, "_await_checks", lambda *a: None)
    monkeypatch.setattr(out, "_await_queue", lambda *a: None)
    monkeypatch.setattr(outside_mod.time, "sleep", lambda s: None)
    out.merge(70, "new", [], 60, 1, "merge")
    assert merged == [("new", "merge")]  # 古い HEAD を前提にマージせず、渡した方式で送る


@pytest.mark.parametrize("appears", [True, False])
def test_名前の違う集計のジョブを待ってマージし_実行が終わっても現れなければ種類を分けて止まる(
    monkeypatch: pytest.MonkeyPatch, appears: bool
) -> None:
    from types import SimpleNamespace

    from ndf.adapters import ci

    def check(name: str, rid: int) -> dict[str, Any]:
        times = {"started_at": "2026-12-14T10:00:00Z", "completed_at": "2026-12-14T10:13:08Z"}
        return {"id": rid, "name": name, "status": "completed", "conclusion": "success", "check_suite": {"id": 5}, **times}

    shards = [check(f"e2e-shard ({k})", k) for k in (1, 2, 3)]
    reads = iter([shards, [*shards, check("e2e", 9)]] if appears else [])
    suites = {"check_suites": [{"id": 5, "status": "in_progress" if appears else "completed"}]}
    merged: list[str] = []
    hub = SimpleNamespace(
        repo="o/r",
        pull=lambda pr: SimpleNamespace(number=pr, merged=False, head_sha="new", mergeable=True),
        in_merge_queue=lambda pr: False,
        check_runs=lambda sha: next(reads, shards),
        rest=lambda *a, **k: suites,
        merge=lambda pr, expect_head, method: (
            merged.append(expect_head) or SimpleNamespace(merged=True, behind=False, kind="merged", detail="")
        ),
    )
    out = Outside(Path("."), "o/r", "Read")
    monkeypatch.setattr(out, "_hub", lambda: hub)
    monkeypatch.setattr(out, "_await_queue", lambda *a: None)
    real = ci.Watch
    monkeypatch.setattr(ci, "Watch", lambda *a, **k: real(*a, **k, sleep=lambda s: None))
    if appears:
        out.merge(641, "new", ["e2e"], 60, 1)
        assert merged == ["new"]
        return
    with pytest.raises(Failed, match="#641 の必須のチェック e2e が現れない") as stopped:
        out.merge(641, "new", ["e2e"], 60, 1)
    assert stopped.value.note == {"kind": "check_missing", "checks": ["e2e"]}
    assert merged == []
