"""`ndf run` がリモートに残った前の作業ブランチを使うか置き換えるか、push が拒まれたときにどう解くか（#6131）。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Callable, Optional

import pytest
from ndf.domains.run import flow, steps
from ndf.domains.run.outside import Answer, Behind

from .conftest import git
from .test_run import Fake, drive

BRANCH = "run/7"


def _push_work(repo: Path, name: str, start: str = "origin/main", text: str = "別のマシンの作業\n") -> str:
    """別のマシンとして `start` の上に `name` を変えたコミットを作り、作業ブランチへ push して ID を返す。"""
    other = repo.parent / f"other-{name}"
    git(repo.parent, "clone", "-q", str(repo.parent / "origin.git"), str(other))
    git(other, "checkout", "-q", "-B", BRANCH, start)
    (other / name).write_text(text)
    git(other, "add", "-A")
    git(other, "commit", "-q", "-m", f"{name} を変える")
    git(other, "push", "-q", "origin", BRANCH)
    return git(other, "rev-parse", "HEAD").strip()


class World(Fake):
    """`during` を 1 回目の AI の作業中に、`merging` を 1 回目のマージの前に行い、マージした作業ブランチのファイルと Issue の追記を残す。"""

    def __init__(self, main: Path, during: Optional[Callable[[], object]] = None):
        super().__init__(main)
        self.during = during
        self.sections: list[str] = []
        self.files: dict[str, str] = {}

    def ask(self, prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
        answer = super().ask(prompt, worktree, step, env)
        if self.during is not None:
            during, self.during = self.during, None
            during()
        return answer

    def append_to_issue(self, number: int, section: str) -> None:
        self.sections.append(section)

    def merge(self, pr: int, head: str, *rest: object, **named: object) -> None:  # type: ignore[override]
        super().merge(pr, head, *rest, **named)  # type: ignore[arg-type]
        origin = self.main.parent / "origin.git"
        assert git(origin, "rev-parse", BRANCH).strip() == head
        self.files = {n: git(origin, "show", f"{BRANCH}:{n}") for n in git(origin, "ls-tree", "--name-only", BRANCH).split()}


def _history(repo: Path, head: str) -> list[str]:
    return git(repo, "rev-list", head).split()


def test_リモートに前の作業があれば_ロックを取り直した記録が無くても_そこから続ける(repo: Path) -> None:
    before = _push_work(repo, "b.txt")
    outside = World(repo)
    data = drive(repo, outside)
    assert data["status"] == "done", data.get("reason")
    assert "took_over" not in data and data["prior"] == before
    assert before in _history(repo, outside.heads[0]) and outside.files["b.txt"] == "別のマシンの作業\n"
    assert f"コミット {before} まで" in outside.prompts[0]
    assert outside.sections == []


@pytest.mark.parametrize("squashed", [True, False])
def test_前の作業がマージ済みなら_マージ先から始める(repo: Path, squashed: bool) -> None:
    before = _push_work(repo, "b.txt")
    if not squashed:
        git(repo.parent / "origin.git", "update-ref", "refs/heads/main", before)
    outside = World(repo)
    if squashed:
        outside.merged_pull = lambda branch: SimpleNamespace(head_sha=before)  # type: ignore[method-assign,assignment,return-value]
    data = drive(repo, outside)
    assert data["status"] == "done", data.get("reason")
    assert "prior" not in data and "前の実行の作業" not in outside.prompts[0]
    assert (before in _history(repo, outside.heads[0])) is not squashed
    # squash でマージ済みのブランチが残っていても push で止まらず、置き換えた ID を残す
    assert [before in s for s in outside.sections] == ([True] if squashed else [])


def test_別々に作られた作業で_push_が拒まれたら_前のコミットの_ID_を_Issue_に残して置き換える(repo: Path) -> None:
    pushed: list[str] = []
    outside = World(repo, lambda: pushed.append(_push_work(repo, "b.txt")))
    data = drive(repo, outside)
    assert data["status"] == "done", data.get("reason")
    assert "b.txt" not in outside.files and [data["replaced_tip"]] == pushed
    (section,) = outside.sections
    assert f"前のコミット: {pushed[0]}" in section and f"置き換えたコミット: {outside.heads[0]}" in section


def test_前のコミットの_ID_を_Issue_に書けなければ_置き換えずに止まる(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pushed: list[str] = []
    outside = World(repo, lambda: pushed.append(_push_work(repo, "b.txt")))

    def broken(number: int, section: str) -> None:
        raise RuntimeError("本文を書けない")

    monkeypatch.setattr(outside, "append_to_issue", broken)
    data = drive(repo, outside)
    assert (data["status"], data["step"]) == ("stopped", "pr") and "本文を書けない" in data["reason"]
    assert git(repo.parent / "origin.git", "rev-parse", BRANCH).strip() == pushed[0]


def test_ロックを取り直されていれば_相手の作業を置き換えずに止まる(repo: Path) -> None:
    pushed: list[str] = []
    left = [False, True]  # 工程 pr の境目では延ばせ、push が拒まれた後には取り直されている
    outside = World(repo)
    job = flow.Job.open(7, repo / ".ndf/run", repo, outside)
    (repo / ".ndf/run").mkdir(exist_ok=True)

    def taken() -> None:
        pushed.append(_push_work(repo, "b.txt"))
        job.held = SimpleNamespace(keep=lambda step, *_how: step != "pr" or left.pop(), lapsed=lambda: False)  # type: ignore[assignment]

    outside.during = taken
    flow.drive(job, flow.load("prototype"), steps.ACTIONS)
    assert job.data["status"] == "stopped" and "別のマシンが取り直した" in job.data["reason"]
    assert git(repo.parent / "origin.git", "rev-parse", BRANCH).strip() == pushed[0] and outside.sections == []


@pytest.mark.parametrize(("name", "asks"), [("b.txt", 1), ("a.txt", 2)])
def test_続きのコミットで_push_が拒まれたら_マージし_衝突は_AI_が解く(repo: Path, name: str, asks: int) -> None:
    first = _push_work(repo, "c.txt")
    more: list[str] = []
    outside = World(repo, lambda: more.append(_push_work(repo, name, f"origin/{BRANCH}", "続き\n")))
    data = drive(repo, outside)
    assert data["status"] == "done", data.get("reason")
    assert {first, more[0]} <= set(_history(repo, outside.heads[0])) and outside.sections == []
    assert outside.calls.count("ask") == asks and data["conflicts"] == asks - 1
    assert "<<<<" not in outside.files["a.txt"] and {name, "c.txt"} <= set(outside.files)


def test_マージの工程で_PR_に足されたコミットは_検査を通してから一緒に_push_する(repo: Path) -> None:
    added: list[str] = []

    class Moving(World):
        def merge(self, pr: int, head: str, *rest: object, **named: object) -> None:  # type: ignore[override]
            if not added:
                git(repo, "commit", "-q", "--allow-empty", "-m", "マージ先が進む")
                git(repo, "push", "-q", "origin", "main")
                added.append(_push_work(repo, "b.txt", f"origin/{BRANCH}"))
                self.merge_errors.append(Behind("遅れている"))
            super().merge(pr, head, *rest, **named)

    outside = Moving(repo)
    data = drive(repo, outside)
    assert data["status"] == "done", data.get("reason")
    assert outside.files["b.txt"] == "別のマシンの作業\n" and outside.sections == []
    # マージ先の空のコミットでは中身が変わらないので流し直さず、PR に足されたコミットをマージした後に流す
    assert outside.calls == ["ask", "check", "pr", "merge", "check", "merge", "close"]


def test_リモートのコミットによらない_push_の失敗は_そのまま止まる(repo: Path) -> None:
    hook = repo.parent / "origin.git/hooks/pre-receive"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    outside = World(repo)
    data = drive(repo, outside)
    assert (data["status"], data["step"]) == ("stopped", "pr") and "pre-receive" in data["reason"]
    assert outside.sections == []
