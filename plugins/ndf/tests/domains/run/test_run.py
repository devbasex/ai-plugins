"""`ndf run` の要点: 最後まで通る・検査の失敗で AI を呼び直して上限で止まる・もう一度実行すると続きから進む。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable, Optional, Sequence

import pytest
from ndf.adapters.github_create import Assignees
from ndf.adapters.github import Pull
from ndf.adapters.secret_lines import redact
from ndf.domains.run import flow, steps
from ndf.domains.run.outside import Answer, Failed, Mode, Outside, Review
from ndf.domains.run.spend import Spend
from strategy_fixture import section

from .conftest import git


def masked(text: str) -> str:
    """PR の本文へ載せる形の要約（行ごとに伏せ字の処理を通す）。"""
    return "\n".join(redact(line) for line in text.splitlines())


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
        self.picks: list[str] = []  # 初期開発の見分けの工程で選ぶ値。尽きたら skip（#6873）
        self.triaged: list[str] = []  # 見分けの工程へ渡した指示
        self.sized: list[str] = []  # 分ける工程へ渡した指示（#6981）
        self.guiding: list[str] = []  # 人の確認の行に手順を書かせる指示（#7055）
        self.guides: list[dict] = []  # その回答の行
        self.split_answer: dict = {  # 分ける工程の回答
            "files": ["a.txt"], "mechanical": False, "scope": None, "scope_files": [], "rest": [], "why": None, "keep": None,
        }  # fmt: skip
        self.criteria_read: list[str] = []  # 受け入れ条件の見直しの工程へ渡した指示（#7034）
        self.kinds_asked: list[str] = []  # 要求の承認が必要かを見分ける指示（#7075）
        self.kind = "other"  # その回答の、Issue の種類
        self.changes_asked: list[str] = []  # 承認した要求の意味が変わったかを見分ける指示（#7076）
        self.changed = "same_meaning"  # その回答
        self.design_asked: list[str] = []  # 先に作るかを判定する指示（#7261）
        self.design_answer = {"screen_mock": False, "design_document": False, "row": "小さな直し", "reason": "文言だけを変える"}
        self.criteria_answers: list[dict] = []  # その回答。尽きたら直しも質問も無し
        self.doc_reads: list[str] = []  # 文書の簡易レビューへ渡した指示（#7032）
        self.doc_answer: dict = {"findings": [], "back": None, "back_reason": None}  # 文書の簡易レビューの回答
        self.waited: list[tuple[int, list[str]]] = []  # 本文の着手の条件に書いた Issue と残り（#6154）
        self.settled = False  # 本文の着手の条件が揃った後か（条件待ちのラベルが外れた）
        self.updated: list[tuple[int, str, str]] = []  # 出した PR へ書き直した題と本文（#6236）
        self.required: Optional[str] = None  # Issue の承認の前にマージしない指定の出どころ。無ければ None（#6300・#6359）
        self.notes: list[tuple[int, str, str]] = []  # 本文に書いた ndf run からの知らせ（#6587）
        self.drafts: list[tuple[int, bool]] = []  # PR を下書きにした（True）・外した（False）順
        self.draft = False  # PR が今、下書きか（#6361）
        self.marked = False  # PR に ndf run が下書きにしたマーカー（ラベル）があるか（#6395）
        self.finished: set[int] = set()  # マージ済みか閉じた PR（#6291）
        self.next_pr = 70  # 次に出す PR の番号

    def ask(self, prompt: str, worktree: Path, step: Any, env: Optional[dict] = None) -> Answer:
        self.calls.append("ask")
        self.envs.append(env)
        self.prompts.append(prompt)
        if step["prompt"] != "docs.md":  # 文書の工程はコードを変えない
            (worktree / "a.txt").write_text(f"{len(self.prompts)}\n")
        tidied = {"chapters": [], "no_chapters": "設計に当たる変更が無い", "screen_changed": False, "mocks": []}
        return Answer(self.summary, "題", Spend(0.5), self.unmet, design_docs=tidied if step["prompt"] == "docs.md" else None)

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
        return Mode("light" if "文言" in self.issue_text["title"] else "standard", ["a.txt"], "選んだ理由", Spend(0.25))

    def decide(self, prompt: str, cwd: Path, step: object, schema: str) -> tuple[dict, Spend, Optional[str]]:
        """切り替えの工程と見分けの工程の AI の代わり。`switches` の向き・`picks` の値を順に選ぶ。"""
        if schema.endswith("split.schema.json"):
            self.sized.append(prompt)
            return self.split_answer, Spend(), None
        if schema.endswith("need_approval.schema.json"):
            self.kinds_asked.append(prompt)
            return {"kind": self.kind, "reason": "本文から決めた"}, Spend(), None
        if schema.endswith("design_first.schema.json"):
            self.design_asked.append(prompt)
            return self.design_answer, Spend(), None
        if schema.endswith("requirement_change.schema.json"):
            self.changes_asked.append(prompt)
            return {"changed": self.changed, "reason": "100 件が 50 件になった"}, Spend(), None
        if schema.endswith("review_criteria.schema.json"):
            self.criteria_read.append(prompt)
            return self.criteria_answers.pop(0) if self.criteria_answers else {"edits": [], "questions": []}, Spend(), None
        if schema.endswith("human_rows.schema.json"):
            self.guiding.append(prompt)
            return {"rows": self.guides}, Spend(0.125), None
        if schema.endswith("need_review.schema.json"):
            self.triaged.append(prompt)
            return {"pick": self.picks.pop(0) if self.picks else "skip", "reason": "見分けた理由"}, Spend(), None
        if schema.endswith("review_docs.schema.json"):
            self.doc_reads.append(prompt)
            return self.doc_answer, Spend(), None
        self.decided.append(prompt)
        return {"toward": self.switches.pop(0) if self.switches else "stay", "reason": "切り替えを決めた理由"}, Spend(), None

    def review(self, prompt: str, cwd: Path, step: object, schema: str) -> Review:
        self.calls.append("review")
        self.prompts.append(prompt)
        return Review(self.findings.pop(0) if self.findings else [], Spend(0.125))

    def close_issue(self, number: int, note: str = "") -> None:
        self.calls.append("close")

    def wait_on(self, number: int, unmet: Sequence[str]) -> None:
        self.waited.append((number, list(unmet)))

    def start_settled(self, number: int) -> bool:
        return self.settled

    def drop_compose(self, worktree: Path) -> list[str]:
        self.dropped.append((worktree, worktree.exists()))
        return []

    def create_pr(self, branch: str, base: str, title: str, body: str, assignees: Assignees) -> int:
        self.calls.append("pr")
        self.bases.append(base)
        self.bodies.append(body)
        number = branch.removeprefix("run/")
        assert body.startswith(f"Issue: https://github.com/o/r/issues/{number}\n\n{masked(self.summary)}")
        assert (f"Refs #{number}" if self.unmet else f"Closes #{number}") in body
        return self.next_pr

    def pull_open(self, pr: int) -> bool:
        return pr not in self.finished

    def update_pr(self, pr: int, title: str, body: str) -> None:
        self.updated.append((pr, title, body))

    def approval_required(self, number: int) -> Optional[str]:
        return self.required

    def note_in_issue(self, number: int, heading: str, text: str) -> None:
        self.notes.append((number, heading, text))

    def set_draft(self, pr: int, draft: bool) -> None:
        self.drafts.append((pr, draft))
        self.draft = draft

    def is_draft(self, pr: int) -> bool:
        return self.draft

    def drafted_by_run(self, pr: int) -> bool:
        return self.marked

    def mark_drafted(self, pr: int, on: bool) -> None:
        self.marked = on

    def merge(self, pr: int, head: str, checks: object, seconds: float, interval: float, method: Optional[str] = None) -> None:
        self.calls.append("merge")
        self.heads.append(head)
        self.methods.append(method)
        if self.merge_errors:
            raise self.merge_errors.pop(0)


class TestsFirst(Fake):
    """テストを先に書く工程ではテストだけを、設計を書く工程では何も変えない AI。"""

    __test__ = False

    def ask(self, prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
        before = (worktree / "a.txt").read_text()
        answer = super().ask(prompt, worktree, step, env)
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
def test_テスト_実装_レビュー_設計の順に進み_本番へのマージの承認で_1_回だけ止まる(repo: Path, mode: str) -> None:
    _with_phase(repo, "early")
    outside = TestsFirst(repo)
    outside.issue_text = FEATURE
    if mode == "strict":
        _strict(outside)
    data = run_with_mode(repo, outside)
    assert (data["status"], data["mode"], data["step"]) == ("waiting", mode, "approve_merge")
    assert [c for c in outside.calls if c != "mode"] == ["ask", "ask", "check", "review", "ask", "pr"]
    tests, build, review, design = [p for p in outside.prompts if "Issue #7" in p and "モードを" not in p]
    assert "受け入れ条件を写したテストだけ" in tests and "先に書いてある受け入れ条件のテストを通す" in build
    assert "決めたこと・捨てた案・前提" in design and FEATURE["body"] in design
    assert "+テスト" in review and "設計も見る" not in review  # 先にコミットしたテストもレビューの差分に載る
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


def test_AI_の要約の秘密の形の行は伏せて_PR_の本文へ載せる(repo: Path) -> None:
    outside = Fake(repo)
    outside.summary = "直した\ntoken = abcdefghijklmnop"  # 作り物の値
    drive(repo, outside)
    [body] = outside.bodies
    assert "abcdefghijklmnop" not in body and "直した\n（伏せた）" in body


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
    assert outside.calls == ["ask", "check", "review", "ask", "check", "review", "ask"]  # 実装 → レビュー → 直し → 設計。PR は同じ
    assert "却下された" in outside.prompts[0] and "危険が書かれていない" in outside.prompts[0]
    assert "無し（1 回目のレビュー）" in outside.prompts[1] and "1 回目の指摘" not in outside.prompts[1]
    assert (data["approvals"][0]["reason"], data["feedback"], data["unmet"]) == ("危険が書かれていない", None, [])
    [(pr, _, body)] = outside.updated  # 最初は Refs で出した PR を、作り直した後の条件（満たした）で Closes に書き直す（#6236）
    assert pr == 70 and body.rstrip().endswith("Closes #7") and "上限" not in body
    review = data["approval"]["verification"]["review"]
    assert (review["rounds"], review["fixes"], review["findings"][0]["handed_to_fix"]) == (3, 1, True)


def test_前の_PR_がマージ済みなら_やり直しは書き換えずに新しい_PR_を出して記録を替える(repo: Path) -> None:
    _with_phase(repo, "early")
    outside = Fake(repo)
    outside.unmet = ("続きの作業",)
    run_with_mode(repo, outside)
    outside = Fake(repo)
    outside.finished, outside.next_pr = {70}, 71  # 人が 1 つ目の PR をマージした（#6291）
    flow.answer(flow.Job.open(7, repo / ".ndf/run", repo, outside), False, "本文に次の作業を書いた")
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"], data["pr"]) == ("waiting", "approve_merge", 71)
    assert outside.updated == [] and outside.calls.count("pr") == 1  # マージ済みの #70 の題と本文は書き換えない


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

    def ask(prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
        if "設計と仕様の変化の説明" in prompt:
            (worktree / "docs/app/detail/a.md").write_text("# a\n決めたこと\n")
        return written(prompt, worktree, step, env)

    outside.ask = ask  # type: ignore[method-assign]
    data = run_with_mode(repo, outside)
    prompt = next(p for p in outside.prompts if "設計と仕様の変化の説明" in p)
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
    assert outside.calls == ["mode", "ask", "ask", "check", "review", "ask", "check", "review", "ask", "pr", "merge", "close"]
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
    run_with_mode(repo, outside)
    first, second = outside.prompts[3], outside.prompts[5]  # mode・テスト・実装・レビュー・直し・レビュー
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
        return Review([], Spend(0.125))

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
        return claude.ClaudeReply(True, {"findings": []}, "", 0.1)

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
    again.issue_text = outside.issue_text  # 本文は変えない（変えると PR の前の読み直しで実装へ戻る。#6544）
    assert run_with_mode(repo, again)["step"] == "approve_merge"
    assert approved_at(repo, again, "approve_merge")["status"] == "done"
    assert again.calls == ["ask", "pr", "merge", "close"]  # 残した指摘を直さずに、設計を書いて PR へ進む
    assert "- [major] a.txt:1（public_contract）引数の形が変わる" in again.bodies[0]


def _strict(outside: Fake) -> None:
    outside.pick_mode = lambda *args: Mode("strict", ["a.txt"], "公開したコントラクトを変える", Spend(0.25))  # type: ignore[method-assign]


def test_初期開発のフェーズでは上限まで残った指摘を_PR_に残して進む(repo: Path) -> None:
    _with_phase(repo, "initial")
    outside = Fake(repo)
    outside.findings = [[MAJOR]]
    folder = repo / ".ndf/run"
    folder.mkdir()
    job = flow.Job.open(7, folder, repo, outside)
    flow.drive(job, flow.load("light"), steps.ACTIONS)  # light は critical が無ければレビューを 1 回だけ行う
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


def _commit_hook(repo: Path, fails: str) -> None:
    """作業場所の commit で動く hook。`fails` が真の間だけ、実行ごとに時刻と所要時間の変わる出力で断る。"""
    hook = repo / ".git/hooks/pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(f'#!/bin/sh\nif {fails}; then echo "$(date +%H:%M:%S) leaks found in 94.4ms"; exit 1; fi\n')
    hook.chmod(0o755)


def test_commit_の_hook_に_1_回落ちると_AI_が出力を読んで直し_commit_から続けて_PR_まで進む(repo: Path, tmp_path: Path) -> None:
    seen = tmp_path / "seen"
    _commit_hook(repo, f"[ ! -e {seen} ] && touch {seen}")
    outside = Fake(repo)
    data = drive(repo, outside)
    assert (data["status"], data["pr"], data["repairs"]) == ("done", 70, 1)
    assert outside.calls == ["ask", "check", "ask", "pr", "merge", "close"]  # 直した後は検査へ戻らず commit から続ける
    assert "## git commit の hook\n" in outside.prompts[1] and "leaks found in 94.4ms" in outside.prompts[1]


def test_commit_の_hook_に落ち続けると_直す回数の上限で止まる(repo: Path) -> None:
    _commit_hook(repo, "true")
    outside = Fake(repo)
    data = drive(repo, outside)
    assert (data["status"], data["step"], data["repairs"]) == ("stopped", "pr", 3)
    assert data["reason"] == "3 回直しても通らない: commit の hook が断った"
    assert outside.calls == ["ask", "check", "ask", "ask", "ask"]


def test_もう一度実行すると続きから進む(repo: Path) -> None:
    outside = Fake(repo)
    outside.merge_errors = [Failed("CI が終わらない")]
    assert drive(repo, outside)["step"] == "merge"
    again = Fake(repo)
    assert drive(repo, again)["status"] == "done"
    assert again.calls == ["merge", "close"]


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

    def ask(prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
        (worktree / "src/deep").mkdir(parents=True, exist_ok=True)
        (worktree / "src/deep/x.py").write_text("1\n")
        (worktree / "src/both.py").write_text("1\n")
        if outside.prompts:
            (worktree / "docs/app/detail/one.md").write_text("直した\n")
        return Fake.ask(outside, prompt, worktree, step)

    def create_pr(branch: str, base: str, title: str, body: str, assignees: Assignees) -> int:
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


def test_文書を_2000_件以上変えても_PR_を作れ_Docs_の行はディレクトリと数だけにする(repo: Path) -> None:
    detail = repo / "docs/app/detail"
    detail.mkdir(parents=True)
    (detail / "one.md").write_text('---\ncovers: ["src/**"]\n---\n# one\n')
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "文書")
    git(repo, "push")
    outside, bodies = Fake(repo), []
    many = 2_327

    def ask(prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
        (worktree / "src").mkdir(exist_ok=True)
        (worktree / "src/x.py").write_text("1\n")
        if outside.prompts:  # 文書の工程
            for i in range(many):
                (worktree / f"docs/app/detail/page-with-a-long-name-{i:05d}.md").write_text("書いた\n")
        return Fake.ask(outside, prompt, worktree, step)

    def create_pr(branch: str, base: str, title: str, body: str, assignees: Assignees) -> int:
        if len(body) > 65_536:
            raise Failed("422 body is too long (maximum is 65536 characters)")
        bodies.append(body)
        return 70

    outside.ask, outside.create_pr = ask, create_pr  # type: ignore[method-assign]
    data = drive(repo, outside)
    assert data["status"] == "done"
    assert len(data["docs"]) > 65_536  # 記録には全部を残す
    assert f"Docs: docs/ {many:,} 件\n\n" in bodies[0]
    assert bodies[0].startswith("Issue: ") and bodies[0].endswith("Closes #7\n")


def test_PR_の本文と題とコミットは_その_Issue_のほかを閉じず_CI_を飛ばさない(repo: Path) -> None:
    """要約と残りの条件に別の Issue を閉じる closing keywords と、CI を飛ばすマーカーがあっても、GitHub が閉じるのはその PR の Issue だけ（#6229）。"""
    from ndf.contracts.closing import CLOSING

    outside = Fake(repo)
    outside.summary = "closed: #5778 と Fixes o/other#3 の後に直す。[skip ci]\n\nskip-checks: true"
    outside.unmet = ("after: #5779",)
    folder = repo / ".ndf/run"
    folder.mkdir(exist_ok=True)
    job = flow.Job.open(7, folder, repo, outside)
    shown: dict[str, str] = {}

    def ask(prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
        return Fake.ask(outside, prompt, worktree, step)._replace(title="題 [ci skip] closes #5778")

    def create_pr(branch: str, base: str, title: str, body: str, assignees: Assignees) -> int:
        shown.update(title=title, body=body, log=git(Path(job.data["worktree"]), "log", "--format=%B", "origin/main..HEAD"))
        return 70

    outside.ask, outside.create_pr = ask, create_pr  # type: ignore[method-assign]
    flow.drive(job, flow.load("prototype"), steps.ACTIONS)
    assert job.data["status"] == "done", job.data.get("reason")
    for text in shown.values():
        assert [m.group(1) for m in CLOSING.finditer(text)] in ([], ["#7"]), text
        assert "[skip ci]" not in text and "[ci skip]" not in text and "skip-checks" not in text, text
    assert "- after: #5779" in shown["body"] and "#5778" in shown["body"] and "o/other#3" in shown["body"]
    assert shown["log"].strip()


def test_上限を超える本文は長いセクションから縮め_Issue_と残りの条件と記録を残す(repo: Path) -> None:
    outside = Fake(repo)
    outside.summary = "要約\n" + "長い説明。" * 30_000
    outside.unmet = ("Issue に表を残す",)
    bodies: list[str] = []

    def create_pr(branch: str, base: str, title: str, body: str, assignees: Assignees) -> int:
        bodies.append(body)  # 要約ごと縮むので、要約を丸ごと求める確かめを外す
        return 70

    outside.create_pr = create_pr  # type: ignore[method-assign]
    data = drive(repo, outside)
    body = bodies[0]
    assert data["pr"] == 70 and len(body) <= 65_536
    assert body.startswith("Issue: https://github.com/o/r/issues/7\n\n")
    assert "長いセクションを縮めた" in body and "ここから後を省いた" in body
    assert "- Issue に表を残す" in body and "<!-- ndf-run: code=" in body and body.endswith("Refs #7\n")


def test_断片の一式なら_先頭の断片の_covers_で章を決め_新しい断片を足させる(repo: Path) -> None:
    for name, covers in {"one": ["src/**"], "other": ["lib/**"]}.items():
        chapter = repo / "docs/app/fragments/detail" / name
        chapter.mkdir(parents=True)
        (chapter / "00100.md").write_text(f"---\ncovers: {json.dumps(covers)}\n---\n")
        (chapter / "00200.md").write_text(f"# {name}\n")
    (repo / "docs/app/fragments/design").mkdir(parents=True)
    (repo / "docs/app/fragments/design/00100.md").write_text("# 設計\n")
    (repo / "docs/app/detail").mkdir(parents=True)
    (repo / "docs/app/detail/one.md").write_text('---\ncovers: ["src/**"]\n---\n')  # 手元で組み立てた写し（数えない）
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "文書")
    git(repo, "push")
    outside = Fake(repo)

    def ask(prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
        (worktree / "src").mkdir(exist_ok=True)
        (worktree / "src/x.py").write_text("1\n")
        if outside.prompts:
            (worktree / "docs/app/fragments/detail/one/00250-1.md").write_text("足した\n")
        return Fake.ask(outside, prompt, worktree, step)

    outside.ask = ask  # type: ignore[method-assign]
    data = drive(repo, outside)
    assert (data["status"], data["docs"]) == ("done", "docs/app/fragments/detail/one/00250-1.md")
    prompt = outside.prompts[1]
    assert "- docs/app/fragments/detail/one（変えたファイル: src/x.py）" in prompt
    assert "- docs/app/fragments/design" in prompt and "other" not in prompt and "docs/app/detail/one.md" not in prompt
    assert "既存の断片に行を足さず" in prompt and "git show origin/docs:" in prompt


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

    def ask(prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
        if outside.prompts:  # 文書の工程: 下書きの決まったことを一式へ写す
            (worktree / "docs/app/detail/one.md").write_text("# one\n使用量ログを残す\n")
        return Fake.ask(outside, prompt, worktree, step)

    folder = repo / ".ndf/run"
    folder.mkdir(exist_ok=True)
    job = flow.Job.open(7, folder, repo, outside)
    shown: dict[str, str] = {}

    def create_pr(branch: str, base: str, title: str, body: str, assignees: Assignees) -> int:  # PR を出す時点のコミットの中身を残す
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
        "『題』: 本番へのマージ",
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
    assert [t["step"] for t in data["times"]] == [
        "review_criteria", "split", "prepare", "build", "split_built", "check", "fix", "check", "need_review", "review",
        "docs", "read_guides", "check_docs", "review_docs", "pr", "approve_merge", "merge", "deploy", "close",
    ]  # fmt: skip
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
