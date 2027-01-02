"""初期開発（`prototype`）で、レビューの後に文書を書く（#7032）: 工程の順・文書の検査・簡易レビュー・戻り先・回数の上限・前の並びの記録。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.domains.run import doc_checks, flow
from ndf.domains.run.outside import Answer, Conflict, Failed
from ndf.domains.run.spend import Spend

from .conftest import git
from .test_run import Fake, drive

DOC = "docs/app/detail/one.md"
CODE_CHECK, DOCS_CHECK, WHOLE_CHECK = "code-lint", "docs-lint", "secrets"
SUITES = [
    {"name": "code", "kind": "lint", "command": CODE_CHECK, "paths": ["a.txt"], "ci_jobs": [".github/workflows/x.yml#code"]},
    {"name": "docs", "kind": "lint", "command": DOCS_CHECK, "paths": ["docs"], "ci_jobs": [".github/workflows/x.yml#docs"]},
    {"name": "whole", "kind": "lint", "command": WHOLE_CHECK},
]


@pytest.fixture
def docs_repo(repo: Path) -> Path:
    """a.txt を受け持つ詳細設計書と、コードだけ・文書だけ・全体を見る検査を持つリポジトリ。"""
    (repo / "docs/app/detail").mkdir(parents=True)
    (repo / DOC).write_text('---\ncovers: ["a.txt"]\n---\n# one\n')
    (repo / ".ndf/project.json").write_text(json.dumps({"test": {"suites": SUITES}}))
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "文書")
    git(repo, "push")
    return repo


class Writes(Fake):
    """実装と直しは a.txt を、文書の AI は文書だけを変え、呼んだ AI と検査の順を `calls` に残す。`fails` は検査ごとの落ちる残りの回数。"""

    def __init__(self, main: Path) -> None:
        super().__init__(main)
        self.fails: dict[str, int] = {}
        self.fix_changes = True  # コードを直す AI が a.txt を変えるか

    def ask(self, prompt: str, worktree: Path, step: Any, env: Optional[dict] = None) -> Answer:
        name = {"build.md": "build", "docs.md": "docs"}.get(step["prompt"], "fix")
        name = "fix_docs" if "reason" in step else name
        self.calls.append(name)
        self.prompts.append(prompt)
        if name in ("docs", "fix_docs"):
            with (worktree / DOC).open("a") as out:
                out.write(f"{len(self.prompts)}\n")
        elif name == "build" or self.fix_changes:
            (worktree / "a.txt").write_text(f"{len(self.prompts)}\n")
        return Answer(f"{name} の要約" if name == "fix_docs" else self.summary, "題", Spend())

    def command(self, command: str, worktree: Path, seconds: float, env: Optional[dict] = None) -> Optional[str]:
        self.calls.append(command)
        self.fails[command] = self.fails.get(command, 0) - 1
        return f"{command} が落ちた" if self.fails[command] >= 0 else None

    def decide(self, prompt: str, cwd: Path, step: object, schema: str) -> tuple:
        if schema.endswith("review_docs.schema.json"):
            self.calls.append("review_docs")
        return super().decide(prompt, cwd, step, schema)


CHECKED = [CODE_CHECK, WHOLE_CHECK]  # 実装は a.txt だけを変えるので、文書だけの検査は流れない
DOCS_CHECKED = [DOCS_CHECK, WHOLE_CHECK]
FINISH = ["pr", "merge", "close"]


def _finding(severity: str, aspect: str, body: str) -> dict[str, Any]:
    return {"severity": severity, "aspect": aspect, "path": DOC, "line": 3, "body": body}


def _answer(*findings: dict[str, Any], back: Optional[str] = None) -> dict[str, Any]:
    return {"findings": list(findings), "back": back, "back_reason": f"{back} を選んだ理由" if back else None}


def test_レビューまで済んだコードに合わせて文書を書き_文書に関わる検査と簡易レビューを通してから_PR_を出す(docs_repo: Path) -> None:
    outside = Writes(docs_repo)
    outside.picks = ["review"]
    data = drive(docs_repo, outside)
    assert data["status"] == "done", data["reason"]
    assert outside.calls == ["build", *CHECKED, "review", "docs", *DOCS_CHECKED, "review_docs", *FINISH]
    assert [t["step"] for t in data["times"]] == [
        "review_criteria", "split", "prepare", "build", "split_built", "check", "need_review", "review", "docs", "read_guides", "check_docs", "review_docs",
        "pr", "approve_merge", "merge", "deploy", "close",
    ]  # fmt: skip
    assert f"+++ b/{DOC}" in outside.doc_reads[0] and "+++ b/a.txt" in outside.doc_reads[0]
    assert "文書の簡易レビュー: 1 回。指摘は無い" in outside.bodies[0]


def test_文書の検査が落ちたら_失敗を渡して文書だけを直し_コードの検査とレビューはやり直さない(docs_repo: Path) -> None:
    outside = Writes(docs_repo)
    ran = outside.command

    def command(name: str, *args: Any, **kwargs: Any) -> Optional[str]:
        if name == DOCS_CHECK and "docs" in outside.calls and "fix_docs" not in outside.calls:
            outside.fails[name] = 1
        return ran(name, *args, **kwargs)

    outside.command = command  # type: ignore[method-assign]
    data = drive(docs_repo, outside)
    assert outside.calls == ["build", *CHECKED, "docs", *DOCS_CHECKED, "fix_docs", *DOCS_CHECKED, "review_docs", *FINISH]
    assert "docs-lint が落ちた" in outside.prompts[-1] and DOC in outside.prompts[-1]
    assert (data["status"], data["repairs"], data["docs_repairs"]) == ("done", 0, 1)


def test_文書の直しは上限の回数で止まり_人へ返す(docs_repo: Path) -> None:
    outside = Writes(docs_repo)
    ran = outside.command

    def command(name: str, *args: Any, **kwargs: Any) -> Optional[str]:
        outside.fails[name] = 1 if name == DOCS_CHECK and "docs" in outside.calls else 0
        return ran(name, *args, **kwargs)

    outside.command = command  # type: ignore[method-assign]
    data = drive(docs_repo, outside)
    most = flow.load("prototype")["docs_repairs"]
    assert (data["status"], data["step"], outside.calls.count("fix_docs")) == ("stopped", "check_docs", most)
    assert f"{most} 回直しても通らない: 文書の検査が 1 件落ちた" in data["reason"] and "pr" not in outside.calls


def test_簡易レビューの文書の指摘は_直して検査だけを通し_読み直さずに_扱いと直した中身を_PR_に載せる(docs_repo: Path) -> None:
    outside = Writes(docs_repo)
    outside.doc_answer = _answer(_finding("major", "misleading", "引数が逆"), _finding("minor", "outdated", "古い名前"))
    data = drive(docs_repo, outside)
    assert data["status"] == "done", data["reason"]
    assert outside.calls == ["build", *CHECKED, "docs", *DOCS_CHECKED, "review_docs", "fix_docs", *DOCS_CHECKED, *FINISH]
    assert "引数が逆" in outside.prompts[-1] and "古い名前" not in outside.prompts[-1]
    body = outside.bodies[0]
    assert "引数が逆 → 文書の工程で直した" in body and "古い名前 → 直さずに残した" in body
    assert "文書を直した中身: fix_docs の要約" in body


def test_文書を変えていない_Issue_では簡易レビューの_AI_を呼ばない(repo: Path) -> None:
    outside = Fake(repo)
    data = drive(repo, outside)
    assert (data["status"], outside.doc_reads) == ("done", [])
    assert "文書の簡易レビュー" not in outside.bodies[0]


def test_文書だけを変えた_Issue_は_コードのレビューが不要でも簡易レビューをする(repo: Path) -> None:
    outside = Fake(repo)
    ask = outside.ask

    def write(prompt: str, worktree: Path, step: Any, env: Optional[dict] = None) -> Answer:
        answer = ask(prompt, worktree, step, env)
        git(worktree, "checkout", "--", "a.txt")
        (worktree / "README.md").write_text("使い方\n")
        return answer

    outside.ask = write  # type: ignore[method-assign]
    data = drive(repo, outside)
    assert (data["status"], data["reviews"], len(outside.doc_reads)) == ("done", 0, 1)


def test_コードの_critical_は_コードを直してレビューまで読み直し_変わったコードに合わせて文書を書き直す(docs_repo: Path) -> None:
    outside = Writes(docs_repo)
    outside.doc_answer = _answer(_finding("critical", "code", "全件を消す"), _finding("major", "outdated", "古い手順"), back="fix")
    data = drive(docs_repo, outside)
    assert data["status"] == "done", data["reason"]
    assert outside.calls == [
        "build", *CHECKED, "docs", *DOCS_CHECKED, "review_docs", "fix", *CHECKED, "review", "docs", *DOCS_CHECKED,
        "fix_docs", *DOCS_CHECKED, *FINISH,
    ]  # fmt: skip
    review = next(p for p in outside.prompts if "# 前の回の指摘" in p)
    assert (
        "文書の簡易レビューの指摘:\n- [critical]" in review
        and "全件を消す" in review
        and "直した差分:\n```diff\ndiff --git a/a.txt" in review
    )
    assert "全件を消す → コードを直した（fix を選んだ理由）" in outside.bodies[0]


def test_作り方からやり直すと選んだら_理由を渡して実装へ戻り_簡易レビューは繰り返さない(docs_repo: Path) -> None:
    outside = Writes(docs_repo)
    outside.doc_answer = _answer(_finding("critical", "code", "全件を消す"), back="build")
    data = drive(docs_repo, outside)
    assert data["status"] == "done", data["reason"]
    assert outside.calls == [
        "build", *CHECKED, "docs", *DOCS_CHECKED, "review_docs", "build", *CHECKED, "review", "docs", *DOCS_CHECKED, *FINISH,
    ]  # fmt: skip
    again = [p for p in outside.prompts if "前の実装をやり直す" in p]
    assert len(again) == 1 and "全件を消す" in again[0] and "build を選んだ理由" in again[0]


@pytest.mark.parametrize("severity", ["major", "minor"])
def test_critical_より軽いコードの問題では戻らず_PR_の本文に残す(docs_repo: Path, severity: str) -> None:
    outside = Writes(docs_repo)
    outside.doc_answer = _answer(_finding(severity, "code", "遅い"))
    data = drive(docs_repo, outside)
    assert outside.calls == ["build", *CHECKED, "docs", *DOCS_CHECKED, "review_docs", *FINISH]
    assert data["status"] == "done" and "遅い → コードの指摘なので直さずに残した" in outside.bodies[0]


def test_コードの指摘を直す_AI_が落ちた後の再実行は_指摘を渡し直す(docs_repo: Path) -> None:
    outside = Writes(docs_repo)
    outside.doc_answer = _answer(_finding("critical", "code", "全件を消す"), back="fix")
    ask = outside.ask

    def fall(prompt: str, worktree: Path, step: Any, env: Optional[dict] = None) -> Answer:
        if "全件を消す" in prompt:
            raise Failed("AI が落ちた")
        return ask(prompt, worktree, step, env)

    outside.ask = fall  # type: ignore[method-assign]
    data = drive(docs_repo, outside)
    assert (data["status"], data["step"]) == ("stopped", "review_docs")
    outside.ask = ask  # type: ignore[method-assign]
    data = drive(docs_repo, outside)
    assert (data["status"], outside.calls.count("fix"), len(outside.doc_reads)) == ("done", 1, 1)


@pytest.mark.parametrize(("changes", "written"), [(False, 1), (True, 2)])
def test_コードの直しから戻ったとき_コードが変わったときだけ文書を書き直す(docs_repo: Path, changes: bool, written: int) -> None:
    outside = Writes(docs_repo)
    outside.fix_changes = changes
    outside.merge_errors = [Failed("CI が落ちた", "## code: failure\nログ")]
    data = drive(docs_repo, outside)
    assert (data["status"], outside.calls.count("fix"), outside.calls.count("docs")) == ("done", 1, written)
    assert len(outside.doc_reads) == 1


def test_直しがテストだけを変えたら_文書を書き直さない(docs_repo: Path) -> None:
    outside = Writes(docs_repo)
    outside.fix_changes = False
    outside.merge_errors = [Failed("CI が落ちた", "## code: failure\nログ")]
    ask = outside.ask

    def fix_test(prompt: str, worktree: Path, step: Any, env: Optional[dict] = None) -> Answer:
        if step["prompt"] == "fix.md":
            (worktree / "tests").mkdir()
            (worktree / "tests/test_a.py").write_text("揺れを直した\n")
        return ask(prompt, worktree, step, env)

    outside.ask = fix_test  # type: ignore[method-assign]
    data = drive(docs_repo, outside)
    assert (data["status"], outside.calls.count("fix"), outside.calls.count("docs")) == ("done", 1, 1)


def test_衝突を解いてもコードが変わらなければ_文書の_AI_を呼ばない(docs_repo: Path) -> None:
    outside = Writes(docs_repo)
    outside.fix_changes = False
    outside.merge_errors = [Conflict("衝突", "a.txt")]
    data = drive(docs_repo, outside)
    assert (data["status"], data["conflicts"], outside.calls.count("docs")) == ("done", 1, 1)


def test_CI_で文書だけの検査が落ちたら_コードでなく文書を直す(docs_repo: Path) -> None:
    outside = Writes(docs_repo)
    outside.merge_errors = [Failed("CI が落ちた", "## docs: failure\n用語の誤り")]
    data = drive(docs_repo, outside)
    assert data["status"] == "done", data["reason"]
    assert outside.calls[-7:] == ["pr", "merge", "fix_docs", *DOCS_CHECKED, "merge", "close"]  # 2 回目の PR は書き換えるだけ
    assert "用語の誤り" in outside.prompts[-1] and (data["repairs"], data["docs_repairs"]) == (0, 1)


@pytest.mark.parametrize("log", ["## docs: failure\n\n\n## code: failure\n", "## 知らない: failure\n", "見出しの無いログ"])
def test_CI_でほかの検査も落ちたら_今と同じくコードの直しへ渡す(docs_repo: Path, log: str) -> None:
    outside = Writes(docs_repo)
    outside.merge_errors = [Failed("CI が落ちた", log)]
    data = drive(docs_repo, outside)
    assert (data["status"], outside.calls.count("fix"), outside.calls.count("fix_docs")) == ("done", 1, 0)


def test_CI_で文書の検査がほかの検査と同じジョブなら_コードの直しへ渡す(docs_repo: Path) -> None:
    """ジョブの名前だけでは、文書とコードのどちらの検査が落ちたかを見分けられない（#7129）。"""
    shared = [{**suite, "ci_jobs": [".github/workflows/x.yml#light"]} for suite in SUITES]
    (docs_repo / ".ndf/project.json").write_text(json.dumps({"test": {"suites": shared}}))
    git(docs_repo, "commit", "-am", "検査を 1 つのジョブにまとめる")
    git(docs_repo, "push")
    outside = Writes(docs_repo)
    outside.merge_errors = [Failed("CI が落ちた", "## light: failure\n秘密らしい値")]
    data = drive(docs_repo, outside)
    assert (data["status"], outside.calls.count("fix"), outside.calls.count("fix_docs")) == ("done", 1, 0)


def test_CI_の文書の失敗が一時的なら_文書を直さずに再実行へ回す(docs_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from ndf.domains.run import steps

    outside, reruns = Writes(docs_repo), []

    def rerun(job: flow.Job, step: Any, failure: Any) -> None:
        reruns.append(job.data["ci_rerun"])
        job.save(ci_rerun=None)

    monkeypatch.setitem(steps.ACTIONS, "rerun_ci", rerun)
    outside.merge_errors = [Failed("CI が落ちた", "## docs: failure\n504")]
    ask = outside.ask

    def transient(prompt: str, worktree: Path, step: Any, env: Optional[dict] = None) -> Answer:
        if "reason" not in step:
            return ask(prompt, worktree, step, env)
        return Answer("変えない", "題", Spend(), ci_rerun="道具の取得が 504")

    outside.ask = transient  # type: ignore[method-assign]
    data = drive(docs_repo, outside)
    assert (data["status"], reruns, data["docs_repairs"]) == ("done", ["道具の取得が 504"], 0)


def test_前の並びで文書まで進んだ記録は_検査とレビューを通してから文書と_PR_へ進む(docs_repo: Path) -> None:
    first = Writes(docs_repo)
    first.fails[CODE_CHECK] = 99
    assert drive(docs_repo, first)["step"] == "check"
    job = flow.Job.open(7, docs_repo / ".ndf/run", docs_repo, first)
    times = [t for t in job.data["times"] if t["step"] in ("split", "prepare", "build")]
    job.save(step="docs", times=times)  # 前の並び: build の次が docs で、検査はまだ
    flow.keep(job)
    outside = Writes(docs_repo)
    outside.picks = ["review"]
    data = drive(docs_repo, outside)
    assert data["status"] == "done", data["reason"]
    # 全体を見る検査は、止まる前に同じ中身で通っている
    assert outside.calls == [CODE_CHECK, "review", "docs", *DOCS_CHECKED, "review_docs", *FINISH]


def test_文書の工程で止まった今の並びの記録は_検査に戻らず文書から続ける(docs_repo: Path) -> None:
    outside = Writes(docs_repo)
    ask = outside.ask

    def fall(prompt: str, worktree: Path, step: Any, env: Optional[dict] = None) -> Answer:
        if step["prompt"] == "docs.md":
            (worktree / "docs/app/half.md").write_text("書きかけ\n")
            raise Failed("AI が落ちた")
        return ask(prompt, worktree, step, env)

    outside.ask = fall  # type: ignore[method-assign]
    assert drive(docs_repo, outside)["step"] == "docs"
    again = Writes(docs_repo)
    data = drive(docs_repo, again)
    assert data["status"] == "done" and data["docs_state"]["files"] == [
        "docs/app/detail/one.md",
        "docs/app/half.md",
    ]  # 書きかけも検査に掛ける
    assert again.calls == ["docs", *DOCS_CHECKED, "review_docs", *FINISH]


def test_文書に関わる検査は_対象の書き方で選ぶ() -> None:
    glob = {"name": "lines", "kind": "lint", "command": "lines", "paths": ["**/*.md"]}
    test = {"name": "doc-test", "command": "doc-test", "paths": ["docs"]}
    unit = {"name": "unit", "command": "unit", "paths": ["."]}
    dotted = {"name": "dotted", "kind": "lint", "command": "dotted", "paths": ["./docs/"]}
    project = {"test": {"suites": [*SUITES, glob, dotted, test, unit]}}

    def commands(path: str) -> list[str]:
        return [str(suite["command"]) for suite in doc_checks.docs_suites(project, [path])]

    assert commands(DOC) == [DOCS_CHECK, WHOLE_CHECK, "lines", "dotted", "doc-test"]
    assert commands("README.md") == [WHOLE_CHECK, "lines"]


# NOTE: 現状固定（#7039 のリファクタリングの前に、文書だけを変えた Issue で文書の工程を省くことを固定する）。
def test_現状固定_文書の一式だけを変えたら_文書の_AI_を呼ばずに工程を省く(docs_repo: Path) -> None:
    class OnlyDocs(Writes):
        def ask(self, prompt: str, worktree: Path, step: Any, env: Optional[dict] = None) -> Answer:
            assert step["prompt"] == "build.md"
            self.calls.append("build")
            (worktree / "docs/app/memo.md").write_text("# 覚え書き\n")
            return Answer(self.summary, "題", Spend())

    outside = OnlyDocs(docs_repo)
    data = drive(docs_repo, outside)
    assert data["status"] == "done", data["reason"]
    assert data["docs"] == "文書だけの変更" and "docs" not in outside.calls
    assert [t["skipped"] for t in data["times"] if t["step"] == "docs"] == [True]


def test_文書の簡易レビューには_テストの差分を渡さない(docs_repo: Path) -> None:
    class Tested(Writes):
        def ask(self, prompt: str, worktree: Path, step: Any, env: Optional[dict] = None) -> Answer:
            (worktree / "test_a.py").write_text("def test_a(): ...\n")
            return super().ask(prompt, worktree, step, env)

    outside = Tested(docs_repo)
    data = drive(docs_repo, outside)
    assert data["status"] == "done", data["reason"]
    assert "+++ b/a.txt" in outside.doc_reads[0] and "test_a.py" not in outside.doc_reads[0]
