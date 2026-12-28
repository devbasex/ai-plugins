"""即時修正（#6393）: 起票せずに、直しのブランチから PR を出して検査・CI・マージ・片付けまで進み、条件を外れたら Issue へ切り替える。"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

import pytest
from ndf.adapters.git import Git
from ndf.adapters.github_create import Assignees
from ndf.adapters.github_pulls import Pull
from ndf.core import places
from ndf.domains.run import advance, flow, order, prior, quickfix
from ndf.domains.run import cli as run_cli
from ndf.domains.run.outside import Failed, Outside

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


APPEND = Outside.append_to_issue  # conftest が差し替える前の本物


class AuthorsFake(FixFake):
    """作者（人か bot）が出した開いている PR #70 を持つ GitHub の差し替え。`fork`・`state` は PR の値。"""

    __test__ = False
    fork, state = False, "open"

    def __init__(self, main: Path):
        super().__init__(main)
        self.appended: list[int] = []  # PR の本文へ書き足した番号

    def pull_reader(self) -> Any:
        head = git(self.main, "ls-remote", "origin", "refs/heads/bot/bump").split()[0]
        pull = Pull(70, self.state, False, head, "bot/bump", "main", "作者の本文", "clean", "bot", "NONE", title="依存を上げる", cross_repository=self.fork)  # fmt: skip
        return SimpleNamespace(pull=lambda number: pull)

    def tracker(self) -> Any:
        return SimpleNamespace(append=lambda number, section: self.appended.append(number), closes_on_merge=True)


def _authors_branch(main: Path) -> str:
    """作者が push したブランチ。同じ名前の手元のブランチは古いままで、会話が開いて未保存の変更を持つ。"""
    _fix_branch(main, "old.txt", branch="bot/bump")
    git(main, "push", "-q", "origin", "bot/bump")
    author = main.parent / "author"
    git(main.parent, "clone", "-q", "-b", "bot/bump", str(main.parent / "origin.git"), str(author))
    (author / "b.txt").write_text("新しい\n")
    git(author, "add", "-A")
    git(author, "commit", "-qm", "依存を上げる")
    git(author, "push", "-q")
    return git(author, "rev-parse", "HEAD").strip()


def _take(repo: Path, monkeypatch: pytest.MonkeyPatch, outside: AuthorsFake, *args: str) -> int:
    _patch(monkeypatch, outside)
    monkeypatch.chdir(repo)
    monkeypatch.setattr(run_cli, "_sweep", lambda main: [])
    return run_cli.main(["70", "--pull", *args])


def test_人か_bot_が出した_PR_を_検査とマージと片付けまで流し_作者の先頭のままマージする(
    repo: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _with_phase(repo, "initial")
    head = _authors_branch(repo)
    opened = tmp_path / "conversation"
    git(repo, "worktree", "add", "-q", str(opened), "bot/bump")
    (opened / "memo.txt").write_text("書きかけ\n")
    outside = AuthorsFake(repo)
    assert _take(repo, monkeypatch, outside) == 0
    assert (outside.calls, outside.heads) == (["check", "merge"], [head])  # PR を作らず、題と本文も書き換えない
    assert outside.updated == [] and (opened / "memo.txt").exists()  # 作者の名前の手元の作業場所には触れない
    assert git(repo, "branch", "--list", "run/70") == "" and "run/70" not in git(repo, "worktree", "list")


def test_人か_bot_が出した_PR_も承認が必要なリポジトリではマージの前に止まり_承認で続く(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _with_phase(repo, "early")
    _authors_branch(repo)
    outside = AuthorsFake(repo)
    assert _take(repo, monkeypatch, outside) != 0
    item = json.loads(capsys.readouterr().out.strip().splitlines()[-1])["items"][0]
    assert (item["name"], item["result"], item["step"], "merge" in outside.calls) == ("#70", "waiting", "approve_merge", False)
    assert run_cli.main(["70", "--approve"]) == 0 and "merge" in outside.calls


def test_検査が落ちれば_AI_の直しを作者のブランチへ足して流す(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _with_phase(repo, "initial")
    head = _authors_branch(repo)
    outside = AuthorsFake(repo)
    outside.failing = 1
    assert _take(repo, monkeypatch, outside) == 0
    assert outside.calls == ["check", "ask", "check", "merge"]
    [merged] = outside.heads
    assert git(repo, "rev-parse", f"{merged}^").strip() == head  # 作者のコミットの上に 1 つ足しただけ


def test_CI_が落ちた_PR_はマージせず_直しを足して_CI_を待ち直してからマージする(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _with_phase(repo, "initial")
    head = _authors_branch(repo)
    outside = AuthorsFake(repo)
    outside.merge_errors = [Failed("#70 の CI が 1 件落ちた", "落ちたログ")]
    assert _take(repo, monkeypatch, outside) == 0
    assert outside.calls == ["check", "merge", "ask", "check", "merge"]
    assert outside.heads[0] == head != outside.heads[1]


def _author_commits(author: Path, name: str, *options: str) -> None:
    (author / name).write_text("作者の続き\n")
    git(author, "add", "-A")
    git(author, "commit", "-qm", f"{name} を変える", *options)


def _undo(author: Path) -> None:
    git(author, "reset", "-q", "--hard", "HEAD^")


def _undo_and_add(author: Path) -> None:
    _undo(author)
    _author_commits(author, "c.txt")


def _amend(author: Path) -> None:
    _author_commits(author, "c.txt", "--amend")


def _rebase(author: Path) -> None:
    git(author, "reset", "-q", "--hard", "origin/main")
    _author_commits(author, "c.txt")


def _add(author: Path) -> None:
    _author_commits(author, "c.txt")


def _run_while(repo: Path, monkeypatch: pytest.MonkeyPatch, change: Callable[[Path], None], fixes: bool) -> tuple[AuthorsFake, str]:
    """PR #70 を流し、最初の push の直前に作者が `change` をして push する。`fixes` なら、その前に AI が手元で直す。作者の先頭を返す。"""
    outside = AuthorsFake(repo)
    outside.failing = int(fixes)
    _patch(monkeypatch, outside)
    quickfix.take_pull(repo, outside.pulls_as_issues(), 70)
    author, real, tips = repo.parent / "author", prior.push, []

    def change_then_push(job: flow.Job, work: Any) -> bool:
        if not tips:
            change(author)
            git(author, "push", "-q", "--force")
            tips.append(git(author, "rev-parse", "HEAD").strip())
        return real(job, work)

    monkeypatch.setattr(prior, "push", change_then_push)
    [job] = advance.run_all([70], None, repo)
    assert job.data["status"] == "done", job.data.get("reason")
    return outside, tips[0]


@pytest.mark.parametrize("fixes", [False, True])
@pytest.mark.parametrize("change", [_undo, _undo_and_add, _amend, _rebase])
def test_作者がコミットを取り消すか書き直したら_前のコミットも手元の直しも戻さず_作者の先頭から続ける(
    repo: Path, monkeypatch: pytest.MonkeyPatch, change: Callable[[Path], None], fixes: bool
) -> None:
    _with_phase(repo, "initial")
    _authors_branch(repo)
    outside, tip = _run_while(repo, monkeypatch, change, fixes)
    assert outside.heads == [tip]  # 作業場所の先頭が作者の先頭と同じで、足したものも置き換えたものも無い


def test_作者がコミットを足しただけなら_手元の直しと作者のコミットの両方を残す(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _with_phase(repo, "initial")
    first = _authors_branch(repo)
    outside, tip = _run_while(repo, monkeypatch, _add, True)
    [head] = outside.heads
    assert {first, tip} <= set(git(repo, "rev-list", head).split())
    assert git(repo, "show", f"{head}:a.txt") != git(repo, "show", f"{tip}:a.txt")  # AI の直しも残る


def test_続きをマージした後に作者がその続きを取り消しても_戻さない(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _with_phase(repo, "initial")
    _authors_branch(repo)
    author = repo.parent / "author"
    real, merged = prior._merge_continuation, []

    def merge_then_undo(job: flow.Job, work: Any, tip: str) -> None:
        real(job, work, tip)
        _undo(author)
        git(author, "push", "-q", "--force")
        merged.append(tip)

    monkeypatch.setattr(prior, "_merge_continuation", merge_then_undo)
    outside, tip = _run_while(repo, monkeypatch, _add, True)
    assert merged == [tip] and outside.heads == [git(author, "rev-parse", "HEAD").strip()]


def test_push_の直前に作者が取り消しても_古い先頭からの早送りで戻さない(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _with_phase(repo, "initial")
    _authors_branch(repo)
    author, real, undone = repo.parent / "author", Git.run, []

    def undo_before_push(self: Git, *args: str) -> str:
        if args[0] == "push" and not undone:  # リモートの先頭を読んだ後、push が届く前
            _undo(author)
            git(author, "push", "-q", "--force")
            undone.append(git(author, "rev-parse", "HEAD").strip())
        return real(self, *args)

    outside = AuthorsFake(repo)
    outside.failing = 1
    _patch(monkeypatch, outside)
    quickfix.take_pull(repo, outside.pulls_as_issues(), 70)
    monkeypatch.setattr(Git, "run", undo_before_push)
    [job] = advance.run_all([70], None, repo)
    assert (job.data["status"], outside.heads) == ("done", undone)


@pytest.mark.parametrize(("attr", "value", "why"), [("fork", True, "フォーク"), ("state", "closed", "開いていない")])
def test_フォークの_PR_と開いていない_PR_は記録を作らずに断る(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], attr: str, value: Any, why: str
) -> None:
    _authors_branch(repo)
    outside = AuthorsFake(repo)
    setattr(outside, attr, value)
    assert _take(repo, monkeypatch, outside) != 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out["cause"]["kind"] == "precondition" and why in out["cause"]["detail"]
    assert outside.calls == []


def test_同じ_PR_を何度渡しても記録を書き換えず_作者の本文に書き足さない(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _authors_branch(repo)
    outside = AuthorsFake(repo)
    _patch(monkeypatch, outside)
    quickfix.take_pull(repo, outside.pulls_as_issues(), 70)
    outside.state = "closed"
    quickfix.take_pull(repo, outside.pulls_as_issues(), 70)
    job = advance._opened(70, places.prepare("ndf-run", repo), repo, outside)
    assert (job.data["branch"], job.data["title"]) == ("bot/bump", "依存を上げる")
    APPEND(job.outside, 70, "## 知らせ")
    assert outside.appended == []
