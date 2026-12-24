"""即時修正（#6393）: 起票せずに、直しのブランチから PR を出して検査・CI・マージ・片付けまで進み、条件を外れたら Issue へ切り替える。"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from ndf.adapters.github_create import Assignees
from ndf.core import places
from ndf.domains.run import advance, flow, order, quickfix
from ndf.domains.run import cli as run_cli

from .conftest import git
from .test_run import Fake, _with_phase

STORY = "## 何が起きたか\n\nボタンが 1 行ずれる\n\n## 原因\n\nCSS の余白の 1 行\n\n## 確かめたこと\n\n直した後に画面で揃った\n"


class FixFake(Fake):
    """即時修正の PR を出す GitHub の差し替え。出した本文を PR の本文として読み返す。"""

    __test__ = False

    def __init__(self, main: Path):
        super().__init__(main)
        self.filed: list[tuple[str, str]] = []  # 起票した Issue の題と本文

    def create_pr(self, branch: str, base: str, title: str, body: str, assignees: Assignees) -> int:
        self.calls.append("pr")
        self.bases.append(base)
        self.bodies.append(body)
        return self.next_pr

    def pull_reader(self) -> Any:
        return SimpleNamespace(issue_text=lambda number: ("ボタンのずれを直す", SimpleNamespace(body=self.bodies[-1])))

    def file(self, title: str, text: str, after: str) -> str:
        self.filed.append((title, text))
        return "https://github.com/o/r/issues/90"


def _fix_branch(main: Path, *files: str, branch: str = "fix/css") -> None:
    """マージ先から `files` を変えたコミットを持つ直しのブランチ（どこにも開いていない）。"""
    git(main, "checkout", "-q", "-b", branch)
    for name in files:
        (main / name).parent.mkdir(parents=True, exist_ok=True)
        (main / name).write_text("直した\n")
    git(main, "add", "-A")
    git(main, "commit", "-qm", "ボタンのずれを直す")
    git(main, "checkout", "-q", "main")


def _patch(monkeypatch: pytest.MonkeyPatch, outside: FixFake) -> None:
    monkeypatch.setattr(advance, "Outside", lambda main, name, tools, account=None: outside)
    monkeypatch.setattr(advance.git.Git, "remote_repo", lambda self: "o/r")


def _start(main: Path, outside: FixFake, story: str = STORY) -> int:
    return quickfix.open_pull(main, outside.pulls_as_issues(), "fix/css", story, None)


def test_経緯の見出しと_テストか再現手順が無ければ足りない所を返す() -> None:
    assert quickfix.story_problems(STORY, ["src/app.css", "tests/test_app.py"]) == []
    assert quickfix.story_problems(STORY + "\n## 再現手順\n\n1. 開く\n", ["src/app.css"]) == []
    missing = quickfix.story_problems("## 何が起きたか\n\nずれる\n", ["src/app.css"])
    assert len(missing) == 3 and all("原因" in m or "確かめたこと" in m or "再現手順" in m for m in missing)


@pytest.mark.parametrize("path", ["tests/a.py", "src/__tests__/a.ts", "a_test.go", "a.spec.ts", "tests/Unit/AppTest.php", "test_a.py"])
def test_言語を問わずテストのファイルを見分ける(path: str) -> None:
    assert quickfix.is_test_path(path)


@pytest.mark.parametrize("path", ["src/latest.txt", "src/app.css", "docs/testing.md"])
def test_テストでないファイルをテストと数えない(path: str) -> None:
    assert not quickfix.is_test_path(path)


def test_起票せずに直しのブランチから_PR_を出し_検査とマージと片付けまで進む(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _with_phase(repo, "initial")
    _fix_branch(repo, "a.txt", "tests/test_a.txt")
    outside = FixFake(repo)
    _patch(monkeypatch, outside)
    pr = _start(repo, outside)
    [job] = advance.run_all([pr], None, repo)
    data = job.data
    assert (data["status"], data["mode"], data["pr"]) == ("done", "quickfix", 70)
    assert outside.calls == ["pr", "check", "merge"]  # Issue を閉じない・AI は呼ばない
    assert outside.bodies[0].startswith(quickfix.MARK) and STORY in outside.bodies[0]  # 経緯は PR の本文に残り、マーカーで探せる
    assert not Path(data["worktree"]).exists()  # 自分で作った作業場所は消す
    assert "fix/css" not in git(repo, "branch", "--list", "fix/css")


def test_会話が開いた作業場所は使って残す(repo: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _with_phase(repo, "initial")
    _fix_branch(repo, "a.txt", "tests/test_a.txt")
    opened = tmp_path / "conversation"
    git(repo, "worktree", "add", "-q", str(opened), "fix/css")
    outside = FixFake(repo)
    _patch(monkeypatch, outside)
    [job] = advance.run_all([_start(repo, outside)], None, repo)
    assert (job.data["status"], Path(job.data["worktree"])) == ("done", opened)
    assert opened.exists()


def test_経緯が足りなければ_PR_を出さずに止まる(repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _fix_branch(repo, "a.txt")
    outside = FixFake(repo)
    _patch(monkeypatch, outside)
    monkeypatch.chdir(repo)
    monkeypatch.setattr(run_cli, "_sweep", lambda main: [])
    body = repo.parent / "story.md"
    body.write_text(STORY)  # テストも再現手順も無い
    assert run_cli.main(["--fix", "fix/css", "--body-file", str(body)]) != 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert (out["status"], out["cause"]["kind"]) == ("stopped", "precondition") and "再現手順" in out["cause"]["detail"]
    assert "pr" not in outside.calls


def test_承認が必要なリポジトリでは即時修正でもマージの前に承認で止まり_approve_で続く(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _with_phase(repo, "early")
    _fix_branch(repo, "a.txt")
    outside = FixFake(repo)
    _patch(monkeypatch, outside)
    monkeypatch.chdir(repo)
    monkeypatch.setattr(run_cli, "_sweep", lambda main: [])
    body = repo.parent / "story.md"
    body.write_text(STORY + "\n## 再現手順\n\n1. 画面を開く\n")
    assert run_cli.main(["--fix", "fix/css", "--body-file", str(body)]) != 0
    item = json.loads(capsys.readouterr().out.strip().splitlines()[-1])["items"][0]
    assert (item["name"], item["result"], item["step"]) == ("#70", "waiting", "approve_merge")
    assert "merge" not in outside.calls
    assert run_cli.main(["70", "--approve"]) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert (out["status"], out["items"][0]["pr"]) == ("ok", 70) and "merge" in outside.calls


def test_マージの順番は_Issue_の作業と同じ列に並び_同じファイルに触る_Issue_は即時修正の_PR_を待つ(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _with_phase(repo, "initial")
    _fix_branch(repo, "a.txt", "tests/test_a.txt")
    outside = FixFake(repo)
    _patch(monkeypatch, outside)
    pr = _start(repo, outside)
    folder = places.prepare("ndf-run", repo)
    seen: list[list[int]] = []

    def merge(number: int, head: str, checks: object, seconds: float, interval: float, method: object = None) -> None:
        # ndf supervisor が流す Issue の、マージの前の順番の確かめ
        seen.append(order.ahead(flow.Job.open(509, folder, repo, Fake(repo)), ["a.txt"]))
        seen.append(order.ahead(flow.Job.open(510, folder, repo, Fake(repo)), ["b.txt"]))
        outside.calls.append("merge")

    outside.merge = merge  # type: ignore[method-assign]
    [job] = advance.run_all([pr], None, repo)
    assert job.data["status"] == "done"
    assert seen == [[pr], []]  # 重なる #509 は待ち、重ならない #510 は待たない


def test_条件を外れたら経緯と直しを引き継いで_Issue_へ切り替え_もう一度実行しても二重に起票しない(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fix_branch(repo, "a.txt", "tests/test_a.txt")
    outside = FixFake(repo)
    _patch(monkeypatch, outside)
    pr = _start(repo, outside)
    fixed = git(repo, "rev-parse", "fix/css").strip()
    folder = places.prepare("ndf-run", repo)
    job = flow.Job.open(pr, folder, repo, outside.pulls_as_issues())
    assert quickfix.to_issue(job, outside, "設定の既定値を変える必要が分かった") == 90
    [(title, text)] = outside.filed
    assert title == "ボタンのずれを直す" and "## 原因" in text and "設定の既定値を変える必要が分かった" in text
    assert quickfix.MARK not in text
    assert git(repo, "ls-remote", "origin", "refs/heads/run/90").split()[0] == fixed  # ndf run 90 は直しのコミットから続ける
    assert "close" in outside.calls  # 即時修正の PR は閉じる
    again = flow.Job.open(pr, folder, repo, outside.pulls_as_issues())
    assert again.data["status"] == flow.CLOSED
    assert quickfix.to_issue(again, outside, "もう一度") == 90 and len(outside.filed) == 1
