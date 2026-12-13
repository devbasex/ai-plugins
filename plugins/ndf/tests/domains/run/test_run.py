"""`ndf run` の要点: 最後まで通る・検査の失敗で AI を呼び直して上限で止まる・もう一度実行すると続きから進む。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Iterable, Optional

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
    from ndf.domains.run import cli as run_cli

    outside = Fake(repo)
    outside.unmet = ("見直しの表を Issue に残す",)
    monkeypatch.chdir(repo)
    monkeypatch.setattr(run_cli, "Outside", lambda main, name, tools: outside)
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


def _with_phase(main: Path, phase: str) -> None:
    path = main / ".ndf/project.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "phase": phase}))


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


def run_past_design(main: Path, outside: Fake, number: int = 7) -> dict:
    """設計の承認で止まった所を承認して、本番へのマージの承認まで進める。"""
    run_with_mode(main, outside, number)
    return approved_at(main, outside, "approve_design", number)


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


def test_standard_は設計の承認で止まり_承認すると実装からマージまで進む(repo: Path) -> None:
    _with_phase(repo, "early")
    outside = Fake(repo)
    outside.issue_text = {"title": "機能を足す", "body": "一覧に絞り込みを足す"}
    data = run_with_mode(repo, outside)
    assert (data["status"], data["mode"], data["step"]) == ("waiting", "standard", "approve_design")
    assert outside.calls == ["mode", "ask"] and "設計書の該当する所へ、決めたことと危険を書く" in outside.prompts[1]
    assert data["approval"]["what"] == "設計" and data["approval"]["summary"] == "要約"
    assert "+1" in data["approval"]["diff"]  # 読む材料は作業場所の差分
    again = Fake(repo)
    run_with_mode(repo, again)
    assert again.calls == []  # 回答が無ければ同じ所で止まり続ける
    job = flow.Job.open(7, repo / ".ndf/run", repo, again)
    flow.answer(job, True)
    run_with_mode(repo, again)
    data = approved_at(repo, again, "approve_merge")
    assert (data["status"], data["pr"]) == ("done", 70)
    assert again.calls == ["ask", "check", "review", "pr", "merge", "close"]
    assert "承認された設計に沿って" in again.prompts[0]
    assert [(a["step"], a["approved"]) for a in data["approvals"]] == [("approve_design", True), ("approve_merge", True)]


def test_却下すると理由を渡して設計からやり直し_もう一度承認で止まる(repo: Path) -> None:
    _with_phase(repo, "early")
    run_with_mode(repo, Fake(repo))
    outside = Fake(repo)
    job = flow.Job.open(7, repo / ".ndf/run", repo, outside)
    flow.answer(job, False, "危険が書かれていない")
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"]) == ("waiting", "approve_design")
    assert outside.calls == ["ask"] and "前の設計は却下された。理由: 危険が書かれていない" in outside.prompts[0]
    assert data["approvals"][0]["reason"] == "危険が書かれていない" and data["feedback"] is None


def test_strict_は書き直す章を渡して一式を先に直し_設計のレビューの指摘を直してから承認を経て実装する(repo: Path) -> None:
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
    finding = {"severity": "major", "aspect": "public_contract", "path": "docs/app/detail/a.md", "line": None, "body": "戻し方が無い"}
    outside.findings = [[finding]]
    data = run_with_mode(repo, outside)
    assert (data["status"], data["mode"], data["step"]) == ("waiting", "strict", "approve_design")
    assert outside.calls == ["ask", "review", "ask"]  # 設計 → レビュー 1 回 → 指摘を直す。直した後は読み直さない
    assert "- docs/app/detail/a.md\n- docs/app/requirements.md\n" in outside.prompts[0] and "other.md" not in outside.prompts[0]
    assert "下書き" in outside.prompts[0] and "要求定義書・設計書・詳細設計書" in outside.prompts[0]
    assert "戻し方が無い" in outside.prompts[2]
    assert (
        data["approval"]["design_review"] == {"rounds": 1, "findings": [finding]} and "+3" in data["approval"]["diff"]
    )  # 差分は直した設計
    flow.answer(flow.Job.open(7, repo / ".ndf/run", repo, outside), False, "危険が足りない")
    data = run_with_mode(repo, outside)
    assert (data["step"], outside.calls[3:]) == ("approve_design", ["ask"])  # 却下で設計へ戻ってもレビューし直さない
    run_past = approved_at(repo, outside, "approve_design")
    assert run_past["step"] == "approve_merge"
    data = approved_at(repo, outside, "approve_merge")
    assert (data["status"], data["pr"]) == ("done", 70)
    assert outside.calls[4:] == ["ask", "ask", "check", "review", "pr", "merge", "close"]  # 承認の後に実装が始まる
    assert "承認された設計に沿って" in outside.prompts[4]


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
    run_past_design(repo, outside)
    data = approved_at(repo, outside, "approve_merge")
    assert (data["status"], data["mode"]) == ("done", "standard")
    assert outside.calls == ["mode", "ask", "ask", "check", "review", "ask", "check", "review", "pr", "merge", "close"]
    assert "引数の形が変わる" in outside.prompts[4] and "気になる" not in outside.prompts[4]  # 直すのは must の重要度だけ
    assert "指針 3" not in outside.prompts[3] and "読みやすさ" in outside.prompts[3]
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
    run_past_design(repo, outside)
    first, second = outside.prompts[3], outside.prompts[5]  # mode・設計・実装・レビュー・直し・レビュー
    assert "無し（1 回目のレビュー）" in first and "+3" in first
    assert "1 回目の指摘:\n- [major] a.txt:1（public_contract）引数の形が変わる\n- [minor]" in second
    assert "-3\n+5" in second  # 直しの AI が a.txt を 3 から 5 へ変えた差分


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
    data = run_past_design(repo, outside)
    assert (data["status"], data["step"], data["reviews"]) == ("stopped", "review", 2)
    assert "2 回レビューしても直すべき指摘が 1 件残った" in data["reason"] and "引数の形が変わる" in data["reason"]
    again = Fake(repo)
    assert run_with_mode(repo, again)["step"] == "approve_merge"
    assert approved_at(repo, again, "approve_merge")["status"] == "done"
    assert again.calls == ["pr", "merge", "close"]
    assert "- [major] a.txt:1（public_contract）引数の形が変わる" in again.bodies[0]


def _strict(outside: Fake) -> None:
    outside.pick_mode = lambda *args: Mode("strict", ["a.txt"], "公開したコントラクトを変える", 0.25)  # type: ignore[method-assign]


CRITICAL = {"severity": "critical", "aspect": "secrets_permissions_approval", "path": "docs/design.md", "line": 3, "body": "秘密が漏れる"}
CODE = {"severity": "critical", "aspect": "existing_code", "path": "docs/design.md", "line": 4, "body": "今の関数と違う"}


def test_standard_は設計のレビューをせず_省いた理由を承認の材料に残す(repo: Path) -> None:
    _with_phase(repo, "early")
    outside = Fake(repo)
    outside.issue_text = {"title": "機能を足す", "body": "一覧に絞り込みを足す"}
    data = run_with_mode(repo, outside)
    assert "review" not in outside.calls
    note = data["approval"]["design_review"]
    assert "設計のレビューをせずに承認へ進んだ" in note["skipped"] and "モード standard: 選んだ理由" in note["skipped"]
    assert "異常系や競合の細部は書かず" in outside.prompts[1]


def test_strict_は設計を_1_回だけレビューし_直した後はやり直さない(repo: Path) -> None:
    _with_phase(repo, "early")
    outside = Fake(repo)
    _strict(outside)
    outside.findings = [[MAJOR, MINOR]]
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"]) == ("waiting", "approve_design")
    assert outside.calls == ["ask", "review", "ask"]  # 設計 → レビュー → 指摘を直す。やり直さない
    assert "既存のコードとの食い違い" in outside.prompts[1] and "異常系の網羅" in outside.prompts[1]
    assert "引数の形が変わる" in outside.prompts[2] and "気になる" not in outside.prompts[2]
    assert data["approval"]["design_review"] == {"rounds": 1, "findings": [MAJOR, MINOR]}
    flow.answer(flow.Job.open(7, repo / ".ndf/run", repo, outside), False, "戻し方が無い")
    data = run_with_mode(repo, outside)
    assert outside.calls[3:] == ["ask"] and data["step"] == "approve_design"  # 却下の後も設計のレビューはやり直さない


@pytest.mark.parametrize(("first", "rounds"), [([CRITICAL], 2), ([CODE], 1)])
def test_strict_は_4_つの観点の重大な指摘のときだけ直した後に_1_回確かめる(repo: Path, first: list, rounds: int) -> None:
    _with_phase(repo, "early")
    outside = Fake(repo)
    _strict(outside)
    outside.findings = [first, [MAJOR]]
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"], data["design_review"]["rounds"]) == ("waiting", "approve_design", rounds)
    assert outside.calls.count("review") == rounds and outside.calls.count("ask") == 2  # 確かめで残った指摘は直さず承認へ
    if rounds == 2:
        assert data["approval"]["design_review"]["findings"] == [MAJOR]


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
    from ndf.domains.run import cli as run_cli

    done, done_pull = _merged_tree(repo, "feat/a")
    (done / "notes.txt").write_text("退避する\n")
    dirty, dirty_pull = _merged_tree(repo, "feat/d")
    (dirty / "feat-d.txt").write_text("直しかけ\n")
    git(repo, "fetch", "-q", "origin")
    monkeypatch.chdir(repo)
    monkeypatch.setattr(run_cli, "Outside", lambda main, name, tools: Fake(main))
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

    from ndf.domains.run import cli as run_cli

    args = run_cli._parser().parse_args(["7", "8", "--concurrency", "2"])
    assert (args.issues, args.concurrency) == ([7, 8], 2)
    with pytest.raises(SystemExit):
        run_cli._parser().parse_args(["7", "--lanes", "2"])
    met = threading.Barrier(2, timeout=10)  # 2 件が同時に動いていなければ待ちが切れて失敗する
    reached: list[int] = []
    monkeypatch.setattr(run_cli, "Outside", lambda main, name, tools: Fake(main))
    monkeypatch.setattr(run_cli.git.Git, "remote_repo", lambda self: "o/r")
    monkeypatch.setattr(run_cli.flow, "run", lambda job, *_: (met.wait(), reached.append(job.number)))
    run_cli._run_all(args.issues, args.concurrency, repo)
    assert sorted(reached) == [7, 8]


def test_サブコマンドは承認で止まって材料を返し_approve_で続きから進む(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from ndf.domains.run import cli as run_cli

    _with_phase(repo, "early")
    monkeypatch.chdir(repo)
    monkeypatch.setattr(run_cli, "Outside", lambda main, name, tools: Fake(main))
    monkeypatch.setattr(run_cli.git.Git, "remote_repo", lambda self: "o/r")
    monkeypatch.setattr(run_cli.github, "client", lambda: None)
    monkeypatch.setattr(run_cli.github, "GitHub", lambda *_: Hub({}))
    assert run_cli.main(["7"]) != 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    item = out["items"][0]
    assert (out["status"], item["result"], item["step"], item["approval"]["what"]) == ("stopped", "waiting", "approve_design", "設計")
    assert run_cli.main(["7", "--approve"]) != 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    item = out["items"][0]
    assert (item["result"], item["step"], item["approval"]["what"]) == ("waiting", "approve_merge", "本番へのマージ")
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
    assert [t["step"] for t in data["times"]] == ["prepare", "build", "docs", "check", "fix", "check", "pr", "merge", "close"]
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
    for number, pid in ((9, os.getpid()), (10, dead.pid)):  # 流している途中と、プロセスが落ちて進んでいない記録
        record = {
            **flow.read(repo / ".ndf/run/x", number),
            "status": "running",
            "step": "build",
            "pid": pid,
            "pid_start": start,
            "host": socket.gethostname(),
        }
        record["times"] = [{"step": "prepare", "start": "2026-12-13T00:00:00+00:00", "end": None, "ok": False}]
        (repo / f".ndf/run/{number}.json").write_text(json.dumps(record))
    waiting = {**flow.read(repo / ".ndf/run/x", 11), "status": "waiting", "step": "approve_design", "approval": {"what": "設計"}}
    (repo / ".ndf/run/11.json").write_text(json.dumps(waiting))
    monkeypatch.chdir(repo)
    assert run_cli.main(["--status"]) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    items = {int(i["name"][1:]): i for i in out["items"]}
    assert {n: i["result"] for n, i in items.items()} == {7: "done", 8: "stopped", 9: "running", 10: "lost", 11: "waiting"}
    assert (items[11]["approval"]["what"], items[11]["started_at"]) == ("設計", None)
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


def _low_disk(monkeypatch: pytest.MonkeyPatch, free: int, after_prune: int) -> list[str]:
    """空きを `free` GiB、`uv cache prune` を打った後は `after_prune` GiB とし、打った記録を返す。下限は 10 GiB。"""
    from collections import namedtuple

    from ndf.core import disk_space
    from ndf.domains.run import room

    usage, pruned = namedtuple("usage", "total used free"), []

    def disk_usage(path: Path) -> object:
        return usage(1000 * 2**30, 0, (after_prune if pruned else free) * 2**30)

    def run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        pruned.append(" ".join(args))
        return subprocess.CompletedProcess(args, 0, "", "")

    real = room.prune_uv_cache
    monkeypatch.setattr(disk_space, "disk_usage", disk_usage)
    monkeypatch.setattr(disk_space, "configured_floor", lambda cwd: 10.0)
    monkeypatch.setattr(room, "which", lambda name: "/usr/bin/uv")
    monkeypatch.setattr(room, "prune_uv_cache", lambda main: real(main, run))
    return pruned


def test_空きが下限を下回れば片付けてから_uv_のキャッシュを縮め_戻れば作業場所を作る(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    done, done_pull = _merged_tree(repo, "feat/a")
    git(repo, "fetch", "-q", "origin")
    outside = Fake(repo)
    outside.pull_reader = lambda: Hub({"feat/a": [done_pull]})  # type: ignore[method-assign]
    pruned = _low_disk(monkeypatch, 5, 50)
    data = drive(repo, outside)
    assert data["status"] == "done", data.get("reason")
    assert not done.exists()  # マージ済みの作業場所は片付けで消えた
    assert pruned and all(p == "uv cache prune" for p in pruned)
    assert "disk" not in data


def test_空きを作っても足りなければ理由を記録と結果に出して止め_作業場所は作らない(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    outside = Fake(repo)
    outside.pull_reader = lambda: Hub({})  # type: ignore[method-assign]
    _low_disk(monkeypatch, 3, 4)
    data = drive(repo, outside)
    assert (data["status"], data["step"]) == ("stopped", "prepare")
    assert "下限 10.0 GiB を下回った" in data["reason"] and "空けた量: 1.0 GiB" in data["reason"]
    assert data["disk"]["freed_gib"] == 1.0 and data["disk"]["items"][0]["result"] == "low"
    assert len(data["disk"]["tried"]) == 2 and outside.calls == []
    assert not (repo / ".worktrees/run/7").exists()
    from ndf.domains.run import cli as run_cli

    item = run_cli._item(flow.Job.open(7, repo / ".ndf/run", repo, outside))
    assert item["disk"]["freed_gib"] == 1.0


class VerifyFake(Fake):
    """検証ブランチの PR とデプロイの待ちも差し替える。`deploy_errors` はデプロイの待ちで上げる例外。"""

    def __init__(self, main: Path, origin: Path):
        super().__init__(main)
        self.origin = origin
        self.picked: dict[str, list[str]] = {}
        self.deploy_errors: list[Exception] = []

    def create_pr(self, branch: str, base: str, title: str, body: str) -> int:
        if base == "main":
            return super().create_pr(branch, base, title, body)
        self.calls.append(f"pr {base}")
        self.picked[base] = git(self.origin, "log", "--format=%s%n%b", f"{base}..{branch}").split()
        assert "Refs #7" in body and "Closes" not in body  # 検証ブランチのマージで Issue を閉じない
        return 80

    def merge(self, pr: int, head: str, checks: object, seconds: float, interval: float, method: Optional[str] = None) -> None:
        if pr == 80:
            self.calls.append("merge qa")
            return
        super().merge(pr, head, checks, seconds, interval, method)

    def required_checks(self, branch: str) -> list[str]:
        return ["qa-ci"]

    def await_deploy(self, workflow: str, branch: str, pr: int, seconds: float, interval: float) -> str:
        self.calls.append(f"deploy {workflow}")
        if self.deploy_errors:
            raise self.deploy_errors.pop(0)
        return "https://github.com/o/r/actions/runs/1"


def _with_verify(main: Path, origin: Path) -> None:
    """carmo-system-console と同じ形: main へ出し、検証ブランチ qa/epsilon へも出してデプロイを待つ。"""
    project = json.loads((main / ".ndf/project.json").read_text())
    strategy = section("web-trunk")
    strategy["branches"]["verify"] = [{"branch": "qa/epsilon", "deploy": "deploy-qa.yml"}]
    project["branch_strategy"] = strategy
    (main / ".ndf/project.json").write_text(json.dumps(project))
    git(main, "commit", "-qam", "検証ブランチの設定")
    git(main, "push", "-q", "origin", "HEAD:refs/heads/main", "HEAD:refs/heads/qa/epsilon")


def drive_standard(main: Path, outside: Fake) -> dict:
    folder = main / ".ndf/run"
    folder.mkdir(exist_ok=True)
    job = flow.Job.open(7, folder, main, outside)
    job.data.setdefault("mode_files", [])  # モードを決める工程が残す値
    flow.drive(job, flow.load("standard"), steps.ACTIONS)
    if (job.data["status"], job.data["step"]) == ("waiting", "approve_design"):
        flow.answer(job, True)  # 設計の承認は検証ブランチの工程より前にある
        job = flow.Job.open(7, folder, main, outside)
        flow.drive(job, flow.load("standard"), steps.ACTIONS)
    return job.data


def test_standard_は検証ブランチへ_cherry_pick_の_PR_を出しデプロイを待ってから_main_へマージする(repo: Path, tmp_path: Path) -> None:
    origin = tmp_path / "origin.git"
    _with_verify(repo, origin)
    outside = VerifyFake(repo, origin)
    data = drive_standard(repo, outside)
    assert data["status"] == "done", data.get("reason")
    assert outside.calls == ["ask", "ask", "check", "review", "pr", "pr qa/epsilon", "merge qa", "deploy deploy-qa.yml", "merge", "close"]
    assert outside.picked["qa/epsilon"] == ["題", "Refs", "#7"]  # 作業ブランチのコミットだけを移す（main の設定のコミットは移さない）
    assert data["verify"]["qa/epsilon"] == {
        "branch": "run/7-for-qa-epsilon", "head": data["verify"]["qa/epsilon"]["head"], "pr": 80, "merged": True,
        "deploy": "https://github.com/o/r/actions/runs/1",
    }  # fmt: skip
    assert outside.bases == ["main"]
    assert not git(origin, "branch", "--list", "run/7-for-qa-epsilon")  # 短命ブランチはマージの後に消す
    assert not (repo / ".worktrees/run/7-for-qa-epsilon").exists()


def test_デプロイが落ちたら理由を残して止まり_再実行でデプロイの待ちから続ける(repo: Path, tmp_path: Path) -> None:
    origin = tmp_path / "origin.git"
    _with_verify(repo, origin)
    outside = VerifyFake(repo, origin)
    outside.deploy_errors = [Failed("qa/epsilon のデプロイ（deploy-qa.yml）が通らない（failure）: https://x")]
    data = drive_standard(repo, outside)
    assert (data["status"], data["step"]) == ("stopped", "verify")
    assert "通らない（failure）" in data["reason"]
    assert "merge" not in outside.calls  # 本番へはマージしない
    again = VerifyFake(repo, origin)
    assert drive_standard(repo, again)["status"] == "done"
    assert again.calls == ["deploy deploy-qa.yml", "merge", "close"]


def test_検証ブランチへの_cherry_pick_が衝突したら止まる(repo: Path, tmp_path: Path) -> None:
    origin = tmp_path / "origin.git"
    _with_verify(repo, origin)
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", "-b", "qa/epsilon", str(origin), str(other))
    (other / "a.txt").write_text("qa だけの変更\n")
    git(other, "commit", "-qam", "qa だけ")
    git(other, "push", "-q")
    outside = VerifyFake(repo, origin)
    data = drive_standard(repo, outside)
    assert (data["status"], data["step"]) == ("stopped", "verify")
    assert "qa/epsilon の上へ作業ブランチのコミットを移すと衝突した" in data["reason"]
    assert not (repo / ".worktrees/run/7-for-qa-epsilon").exists()


def test_デプロイの待ちはマージのコミットの実行が終わるまで読み直し_落ちたら理由を返す(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from ndf.domains.run import outside as outside_mod

    asked: list[tuple[str, str, str]] = []

    def hub_of(*reads: list[dict]) -> SimpleNamespace:
        rows = iter(reads)
        return SimpleNamespace(
            pull=lambda pr: SimpleNamespace(merge_sha="m1"),
            workflow_runs=lambda w, b, c: asked.append((w, b, c)) or next(rows),
        )

    out = Outside(Path("."), "o/r", "Read")
    monkeypatch.setattr(outside_mod.time, "sleep", lambda s: None)
    done = {"status": "completed", "conclusion": "success", "html_url": "https://ok"}
    monkeypatch.setattr(out, "_hub", lambda: hub_of([], [{**done, "status": "in_progress"}], [done]))
    assert out.await_deploy("deploy-qa.yml", "qa/epsilon", 80, 60, 1) == "https://ok"
    assert asked == [("deploy-qa.yml", "qa/epsilon", "m1")] * 3
    monkeypatch.setattr(out, "_hub", lambda: hub_of([{**done, "conclusion": "failure", "html_url": "https://ng"}]))
    with pytest.raises(Failed, match="通らない（failure）: https://ng"):
        out.await_deploy("deploy-qa.yml", "qa/epsilon", 80, 60, 1)
