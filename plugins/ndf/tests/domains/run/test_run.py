"""`ndf run` の要点: 最後まで通る・検査の失敗で AI を呼び直して上限で止まる・もう一度実行すると続きから進む。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Optional

import pytest
from ndf.domains.run import flow, steps
from ndf.domains.run.outside import Answer, Behind, Failed, Outside


def git(cwd: Path, *args: str) -> str:
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    return subprocess.run(["git", *who, *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


class Fake(Outside):
    """AI と GitHub の差し替え。`failing` は検査が落ちる残りの回数。"""

    def __init__(self, main: Path):
        super().__init__(main, "o/r", "Read")
        self.calls: list[str] = []
        self.prompts: list[str] = []
        self.failing = 0
        self.merge_errors: list[Exception] = []

    def ask(self, prompt: str, worktree: Path, seconds: float) -> Answer:
        self.calls.append("ask")
        self.prompts.append(prompt)
        (worktree / "a.txt").write_text(f"{len(self.prompts)}\n")
        return Answer("要約", "題", 0.5)

    def command(self, command: str, worktree: Path, seconds: float) -> Optional[str]:
        self.calls.append("check")
        self.failing -= 1
        return "だめな所" if self.failing >= 0 else None

    def issue(self, number: int) -> dict:
        return {"title": "直す", "body": "本文 {そのまま}"}

    def close_issue(self, number: int) -> None:
        self.calls.append("close")

    def create_pr(self, branch: str, base: str, title: str, body: str) -> int:
        self.calls.append("pr")
        assert "Closes #7" in body
        return 70

    def merge(self, pr: int, checks: object, seconds: float, interval: float) -> None:
        self.calls.append("merge")
        if self.merge_errors:
            raise self.merge_errors.pop(0)


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for key in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME"):
        monkeypatch.setenv(key, "t")
    for key in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL"):
        monkeypatch.setenv(key, "t@example.com")
    seed, main = tmp_path / "seed", tmp_path / "main"
    (seed / ".ndf").mkdir(parents=True)
    (seed / ".ndf/project.json").write_text(json.dumps({"test": {"suites": [{"name": "l", "kind": "lint", "command": "lint"}]}}))
    (seed / "a.txt").write_text("0\n")
    git(seed, "init", "-b", "main")
    git(seed, "add", "-A")
    git(seed, "commit", "-m", "始め")
    git(tmp_path, "clone", "--bare", str(seed), "origin.git")
    git(tmp_path, "clone", str(tmp_path / "origin.git"), str(main))
    return main


def drive(main: Path, outside: Fake) -> dict:
    folder = main / ".ndf/run"
    folder.mkdir(exist_ok=True)
    job = flow.Job.open(7, folder, main, outside)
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


def test_検査の失敗は_AI_が直し_上限で止まる(repo: Path) -> None:
    outside = Fake(repo)
    outside.failing = 99
    data = drive(repo, outside)
    assert (data["status"], data["step"]) == ("stopped", "check")
    assert outside.calls == ["ask", "check"] * 4
    assert "だめな所" in outside.prompts[1]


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

    def moved(*args: object) -> Answer:
        if not outside.prompts:  # 実装の間に、マージ先の同じ行が変わる
            (other / "a.txt").write_text("other\n")
            git(other, "commit", "-am", "別の変更")
            git(other, "push")
        return Fake.ask(outside, *args)  # type: ignore[arg-type]

    outside.ask = moved  # type: ignore[method-assign]
    outside.merge_errors = [Behind("衝突")]
    assert drive(repo, outside)["status"] == "done"
    assert outside.calls == ["ask", "check", "pr", "merge", "ask", "check", "merge", "close"]
    assert git(tmp_path / "origin.git", "log", "--format=%s", "main").splitlines() == ["別の変更", "始め"]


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

    def ask(prompt: str, worktree: Path, seconds: float) -> Answer:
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

    def ask(prompt: str, worktree: Path, seconds: float) -> Answer:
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


def test_サブコマンドは結果_JSON_で_ok_を返す(repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    from ndf.domains.run import cli as run_cli

    monkeypatch.chdir(repo)
    monkeypatch.setattr(run_cli, "Outside", lambda main, name, tools: Fake(main))
    monkeypatch.setattr(run_cli.git.Git, "remote_repo", lambda self: "o/r")
    assert run_cli.main(["7"]) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert (out["status"], out["items"][0]["pr"]) == ("ok", 70)
