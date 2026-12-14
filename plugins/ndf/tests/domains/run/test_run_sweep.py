"""片付け（`worktree.sweep`）は、実行中の `ndf run` の作業場所とブランチを、同じ名前のマージ済みの PR があっても消さない（#5981）。"""

from __future__ import annotations

import argparse
import os
import socket
import subprocess
from pathlib import Path
from typing import Optional

import pytest
from ndf import process_start
from ndf.adapters.git import Git
from ndf.adapters.github import Pull
from ndf.domains.run import cli as run_cli
from ndf.domains.run import flow, procedures, report, room, steps
from ndf.domains.run.outside import Answer
from ndf.domains.worktree import cli as worktree_cli

from .conftest import git
from .test_run import Fake


class MergedHub:
    """どのブランチにもマージ済みの PR がある GitHub。"""

    def __init__(self, *_: object) -> None: ...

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
        def ask(self, prompt: str, worktree: Path, seconds: float, env: Optional[dict] = None) -> Answer:
            assert run_cli._sweep(merged) == []
            kept.append(worktree.exists() and "run/7" in git(merged, "branch", "--list", "run/7"))
            return super().ask(prompt, worktree, seconds, env)

    job = flow.Job.open(7, merged / ".ndf/run", merged, Swept(merged))
    job.data["mode_reason"] = "テスト"
    flow.run(job, lambda job, step: procedures.decided(users="initial"), steps.ACTIONS)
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


def test_検証ブランチへの短命ブランチも実行中の_Issue_のものとみなし_ほかの名前は見ない(merged: Path) -> None:
    folder = merged / ".ndf/run"
    _leave(merged, 8, status=flow.RUNNING, pid=os.getpid(), host=socket.gethostname(), pid_start=process_start.recorded_start(os.getpid()))
    assert report.branch_in_use(folder, "run/8-for-qa-epsilon")
    assert not any(report.branch_in_use(folder, b) for b in ("run/80", "feat/8", "run/8x"))
