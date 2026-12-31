"""片付け（`worktree.sweep`）は、実行中の `ndf run` の作業場所とブランチを、同じ名前のマージ済みの PR があっても消さない（#5981）。"""

from __future__ import annotations

import argparse
import os
import socket
import subprocess
from collections.abc import Iterable
from pathlib import Path
from typing import Optional

import pytest
from ndf import process_start
from ndf.adapters.git import Git
from ndf.adapters.github import Pull
from ndf.domains.run import cli as run_cli
from ndf.domains.run import flow, prior, report, room, steps
from ndf.domains.run.outside import Answer
from ndf.domains.worktree import cli as worktree_cli

from .conftest import git
from .test_run import Fake


class MergedHub:
    """どのブランチにもマージ済みの PR があり、`opened` のほかの Issue は閉じている GitHub。"""

    opened: frozenset[int] = frozenset()

    def __init__(self, *_: object) -> None: ...

    def nodes(self, numbers: Iterable[int], node: str, fields: str) -> dict[int, dict]:
        return {n: {"state": "OPEN" if n in self.opened else "CLOSED"} for n in numbers}

    def pulls_by_head(self, branches: list[str]) -> dict[str, list[Pull]]:
        closed = "2026-12-13T00:00:00Z"
        return {b: [Pull(1, "closed", True, "", b, "main", "", "clean", "u", "MEMBER", closed_at=closed)] for b in branches}


@pytest.fixture
def merged(repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(run_cli.github, "GitHub", MergedHub)
    monkeypatch.setattr(run_cli.github, "client", lambda: None)
    monkeypatch.setattr(run_cli.git.Git, "remote_repo", lambda self: "o/r")
    monkeypatch.chdir(repo)
    return repo


def _leave(repo: Path, number: int, **values: object) -> Path:
    """記録と、作ったばかりの作業場所（未コミットの変更も push していないコミットも無い）を残す。"""
    tree = repo / f".worktrees/run/{number}"
    git(repo, "worktree", "add", "-q", "-b", f"run/{number}", str(tree), "origin/main")
    job = flow.Job.open(number, repo / ".ndf/run", repo, Fake(repo))
    job.data.update(values)
    flow.keep(job)
    return tree


def test_流し直している途中で別の_ndf_run_が片付けても_作業場所とブランチは消えずに最後まで進む(merged: Path) -> None:
    kept = []

    class Swept(Fake):
        def ask(self, prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
            assert run_cli._sweep(merged) == []
            kept.append(worktree.exists() and "run/7" in git(merged, "branch", "--list", "run/7"))
            return super().ask(prompt, worktree, step, env)

    job = flow.Job.open(7, merged / ".ndf/run", merged, Swept(merged))
    job.data["mode_reason"] = "テスト"
    flow.run(job, lambda job, step: "prototype", steps.ACTIONS)
    assert job.data["status"] == "done"
    assert kept == [True]


@pytest.mark.parametrize("caller", ["run", "room", "worktree"])
def test_どの片付けの入り口も_実行中の作業場所だけを残し_実行中でないものは消す(merged: Path, caller: str) -> None:
    dead = subprocess.Popen(["true"])
    dead.wait()
    me = {"host": socket.gethostname(), "pid_start": process_start.recorded_start(os.getpid())}
    running = _leave(merged, 8, status=flow.RUNNING, pid=os.getpid(), **me)
    relaunching = _leave(merged, 9, status=flow.STOPPED, relaunch={"to": "99.0.0"})
    gone = [
        _leave(merged, 10, status=flow.RUNNING, pid=dead.pid, **me),  # 落ちた
        _leave(merged, 11, status=flow.STOPPED),
        _leave(merged, 12, status=flow.DONE),
    ]

    if caller == "run":
        run_cli._sweep(merged)
    elif caller == "worktree":
        done = worktree_cli._sweep(argparse.Namespace(cwd=merged), worktree_cli.repo.locate(Git(merged)))
        assert done["metrics"]["branch:deleted"] == 3
    else:
        outside = Fake(merged)
        outside.pull_reader = MergedHub  # type: ignore[method-assign]
        room._sweep_merged(flow.Job.open(8, merged / ".ndf/run", merged, outside))

    assert running.exists() and relaunching.exists() and not any(t.exists() for t in gone)
    assert git(merged, "for-each-ref", "--format=%(refname:short)", "refs/heads/run").split() == ["run/8", "run/9"]


def test_続きが残る実行の作業場所は_止まっていても_Issue_が開いている間は残す(merged: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """GitHub の上限などで止まり、続きの順番を待つ実行（#7857）。"""
    monkeypatch.setattr(MergedHub, "opened", frozenset({10}))
    waiting, closed = _leave(merged, 10, status=flow.STOPPED), _leave(merged, 11, status=flow.STOPPED)

    assert run_cli._sweep(merged) == []

    assert waiting.exists() and not closed.exists()


def _merged_tree(repo: Path) -> tuple[Path, str]:
    """前の PR が squash でマージされた後に残った `run/7` の作業場所と、マージした先頭。マージ先は先へ進んでいる。"""
    tree = _leave(repo, 7, status=flow.STOPPED)
    (tree / "design.md").write_text("前の設計\n", encoding="utf-8")
    git(tree, "add", "-A")
    git(tree, "commit", "-q", "-m", "設計")
    git(repo, "merge", "--squash", "-q", "run/7")
    git(repo, "commit", "-q", "-m", "設計 (squash)")
    git(repo, "push", "-q", "origin", "HEAD:main")
    git(repo, "fetch", "-q", "origin")
    return tree, git(tree, "rev-parse", "HEAD").strip()


@pytest.mark.parametrize("merged_before", [True, False])
def test_残した作業場所の先頭がマージ済みなら_書きかけを保ってマージ先から続ける(repo: Path, merged_before: bool) -> None:
    tree, head = _merged_tree(repo)
    (tree / "design.md").write_text("直しかけの設計\n", encoding="utf-8")
    outside = Fake(repo)
    pull = Pull(1, "closed", True, head if merged_before else "0" * 40, "run/7", "main", "", "", "u", "MEMBER")
    outside.merged_pull = lambda branch: pull  # type: ignore[method-assign]
    job = flow.Job.open(7, repo / ".ndf/run", repo, outside)
    job.data.update(remote="origin", base="main")

    prior.advance_kept(job, Git(repo), "run/7", tree)

    want = "origin/main" if merged_before else head
    assert git(tree, "rev-parse", "HEAD") == git(repo, "rev-parse", want)
    assert (tree / "design.md").read_text(encoding="utf-8") == "直しかけの設計\n"


def test_検証ブランチへの短命ブランチも実行中の_Issue_のものとみなし_ほかの名前は見ない(merged: Path) -> None:
    folder = merged / ".ndf/run"
    _leave(merged, 8, status=flow.RUNNING, pid=os.getpid(), host=socket.gethostname(), pid_start=process_start.recorded_start(os.getpid()))
    assert report.branch_in_use(folder, "run/8-for-qa-epsilon", merged)
    assert not any(report.branch_in_use(folder, b, merged) for b in ("run/80", "feat/8", "run/8x"))
