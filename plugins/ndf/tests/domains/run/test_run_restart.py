"""`ndf run <番号> --restart`: 止まった実行の作業場所・ブランチ・開いた PR を片付け、最初の工程から流す（#6481）。"""

from __future__ import annotations

import json
import os
import socket
from pathlib import Path

import pytest
from ndf import process_start
from ndf.core import issue_body
from ndf.domains.run import advance, flow
from ndf.domains.run import cli as run_cli
from ndf.domains.run.outside import Failed

from .conftest import git
from .test_run import Fake, Hub, _with_phase


class Pulls(Fake):
    """PR の状態（開いている・マージ済み）と、閉じた PR・`## 進行` に足した行を持つ偽物。"""

    def __init__(self, main: Path, merged: bool = False):
        super().__init__(main)
        self.merged = merged
        self.closed: list[int] = []
        self.progress: list[tuple[int, str]] = []

    def pull_merged(self, pr: int) -> bool:
        return self.merged

    def pull_open(self, pr: int) -> bool:
        return not self.merged and pr not in self.closed

    def close_pull(self, pr: int) -> None:
        self.closed.append(pr)

    def add_progress(self, number: int, line: str) -> None:
        self.progress.append((number, line))


@pytest.fixture
def stopped(repo: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    """初期開発のフェーズで Issue 7 を流し、PR #70 を出した後のマージで止めた記録。"""
    _with_phase(repo, "initial")
    monkeypatch.chdir(repo)
    monkeypatch.setattr(run_cli.git.Git, "remote_repo", lambda self: "o/r")
    monkeypatch.setattr(run_cli.github, "client", lambda: None)
    monkeypatch.setattr(run_cli.github, "GitHub", lambda *_: Hub({}))
    first = Fake(repo)
    first.merge_errors = [Failed("衝突の解き方を誤った")]
    monkeypatch.setattr(advance, "Outside", lambda main, name, tools, account=None: first)
    data = advance.run_all([7], 1, repo)[0].data
    assert (data["status"], data["step"], data["pr"]) == ("stopped", "merge", 70)
    return data


def _restart(monkeypatch: pytest.MonkeyPatch, outside: Fake, capsys: pytest.CaptureFixture[str]) -> dict:
    """`ndf run 7 --restart` を打ち、結果 JSON を返す。"""
    monkeypatch.setattr(advance, "Outside", lambda main, name, tools, account=None: outside)
    capsys.readouterr()
    run_cli.main(["7", "--restart"])
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def _branches(repo: Path) -> tuple[str, str]:
    """手元とリモートの `run/7` のブランチ（無ければ空）。"""
    return git(repo, "branch", "--list", "run/7").strip(), git(repo, "ls-remote", "--heads", "origin", "run/7").strip()


def test_止まった実行を_restart_すると_作業場所とブランチを消し_PR_を閉じて最初の工程から流れる(
    repo: Path, stopped: dict, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    tree = Path(stopped["worktree"])
    assert tree.exists() and all(_branches(repo))
    again = Pulls(repo)
    out = _restart(monkeypatch, again, capsys)
    assert again.closed == [70]
    assert again.calls == ["ask", "check", "pr", "merge", "close"]  # 止まったマージでなく、最初の工程から流れる
    assert "衝突の解き方を誤った" not in "".join(again.prompts)  # 前の実行の記録を引き継がない
    assert (out["status"], out["items"][0]["result"]) == ("ok", "done")


def test_restart_の結果に片付けたものが並び_Issue_の進行に_1_行残る(
    repo: Path, stopped: dict, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    again = Pulls(repo)
    out = _restart(monkeypatch, again, capsys)
    assert out["items"][0]["restarted"] == {"worktree": stopped["worktree"], "branch": "run/7", "closed_pr": 70}
    [(number, line)] = again.progress
    assert number == 7 and line.startswith("- 最初からやり直した") and "PR #70 を閉じた" in line
    assert issue_body.human_progress(line) == []  # 人の作業の結果と読まれない（#7102）


def test_restart_は前の作業場所とブランチを消してから作り直す(repo: Path, stopped: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    """片付けの後に最初の工程が同じ場所へ作り直すので、片付けたことは前の作業場所の変更が消えたことで見る。"""
    (Path(stopped["worktree"]) / "壊れた.txt").write_text("誤った方向の変更\n")
    monkeypatch.setattr(advance, "Outside", lambda main, name, tools, account=None: Pulls(repo))
    monkeypatch.setattr(flow, "run", lambda job, choose, actions: None)  # 片付けた後で止め、作り直す前を見る
    job = advance.run_all([7], 1, repo, from_start=True)[0]
    assert not Path(stopped["worktree"]).exists()
    assert _branches(repo) == ("", "")
    assert "step" not in job.data and "pr" not in job.data  # 記録は始めから
    assert job.data["usd"] == stopped["usd"]  # 使用量は引き継ぐ


def test_PR_がマージ済みの実行には断り_理由を返して何も片付けない(
    repo: Path, stopped: dict, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    again = Pulls(repo, merged=True)
    out = _restart(monkeypatch, again, capsys)
    item = out["items"][0]
    assert (out["status"], item["result"]) == ("stopped", "stopped")
    assert "PR #70 がマージ済み" in item["reason"]
    assert again.calls == [] and again.closed == [] and again.progress == []
    assert Path(stopped["worktree"]).exists() and all(_branches(repo))


def test_動いている実行には断り_理由を返して何も片付けない(
    repo: Path, stopped: dict, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    parent = os.getppid()
    job = flow.Job.open(7, repo / ".ndf/run", repo, Fake(repo))
    job.data.update(status=flow.RUNNING, pid=parent, pid_start=process_start.recorded_start(parent), host=socket.gethostname())
    flow.keep(job)
    again = Pulls(repo)
    out = _restart(monkeypatch, again, capsys)
    item = out["items"][0]
    assert (out["status"], item["result"]) == ("stopped", "stopped")
    assert item["reason"] == f"別のプロセス（pid {parent}）が進めている"
    assert again.calls == [] and again.closed == [] and again.progress == []
    assert Path(stopped["worktree"]).exists()


@pytest.mark.parametrize("extra", [[], ["--approve"], ["--reject", "理由"]])
def test_restart_には_Issue_の番号を渡し_承認の回答と一緒に渡さない(extra: list[str]) -> None:
    argv = ["--restart", *extra] if not extra else ["7", "--restart", *extra]
    with pytest.raises(SystemExit):
        run_cli.main(argv)


# NOTE: 現状固定（#7039 のリファクタリングの前に、一緒に渡せない引数の断り方と、先に出る理由を固定する）。
@pytest.mark.parametrize(
    ("argv", "told"),
    [
        (["--fix", "x"], "--fix には PR の本文（経緯）のファイルを --body-file で渡す"),
        ([], "Issue の番号か --release か --fix を渡す"),
        (["--approve"], "Issue の番号か --release か --fix を渡す"),
        (["7", "--commit", "abc"], "--commit は --release と一緒に渡す"),
        (["--release", "patch", "--reject", "理由"], "--reject には Issue の番号を、--approve には Issue の番号か --release を渡す"),
        (["--release", "patch", "--restart"], "--restart には Issue の番号を渡し、--approve・--reject・--fix と一緒に渡さない"),
        (["7", "--restart", "--approve"], "--restart には Issue の番号を渡し、--approve・--reject・--fix と一緒に渡さない"),
    ],
)
def test_現状固定_引数の組み合わせの誤りは理由を出して終わる(argv: list[str], told: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as ended:
        run_cli.main(argv)
    assert ended.value.code == 2 and f"error: {told}" in capsys.readouterr().err
