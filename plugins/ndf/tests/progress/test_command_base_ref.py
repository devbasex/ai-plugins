"""差分の起点を求める関数 `command.base_ref`（`ndf.progress.command`）。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import strategy_fixture

from ndf.adapters.git import Completed, Git, GitError
from ndf.progress import command


def _git(repo: Path, *args: str) -> None:
    env = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run(["git", "-C", str(repo), *env, *args], check=True, capture_output=True)


def _sprint_branch_repo(repo: Path) -> None:
    """ベースブランチ develop（ブランチ戦略 web-develop）から切ったスプリントブランチ sprint/s1 に居るリポジトリにする。"""
    _git(repo, "checkout", "-q", "-b", "develop")
    strategy_fixture.write(repo, "web-develop")
    (repo / "README.md").write_text("base\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    _git(repo, "checkout", "-q", "-b", "sprint/s1")


def _remote(name: str) -> command.BaseRef:
    return command.BaseRef(f"refs/remotes/{name}", name)


def _local(name: str) -> command.BaseRef:
    return command.BaseRef(f"refs/heads/{name}", name)


def test_base_ref_is_the_remote_tracking_branch_before_the_local_one(repo):
    # #4634 の決定 1: 追跡ブランチを読めればそれを、読めなければ手元のブランチを使う。リモート名は作業場所の設定から読む
    _sprint_branch_repo(repo)
    _git(repo, "update-ref", "refs/remotes/origin/develop", "HEAD")
    _git(repo, "update-ref", "refs/remotes/origin/release", "HEAD")
    assert command.base_ref(Git(repo), "develop") == _remote("origin/develop")  # 手元にもある
    assert command.base_ref(Git(repo), "release") == _remote("origin/release")  # 追跡ブランチだけ
    (repo / ".ndf" / "worktree.json").write_text(json.dumps({"version": 1, "remote": "upstream"}), encoding="utf-8")
    assert command.base_ref(Git(repo), "develop") == _local("develop")


def test_base_ref_does_not_take_a_tag_of_the_same_name_for_the_tracking_branch(repo):
    _sprint_branch_repo(repo)
    _git(repo, "tag", "origin/develop")
    assert command.base_ref(Git(repo), "develop") == _local("develop")


def test_base_ref_is_the_local_branch_when_the_remote_name_cannot_be_read(repo, monkeypatch):
    _sprint_branch_repo(repo)

    def remote(self: Git) -> str:
        raise GitError("主 worktree を求められない")

    monkeypatch.setattr(Git, "remote", remote)
    assert command.base_ref(Git(repo), "develop") == _local("develop")


def test_base_ref_is_resolved_once_while_a_stage_starts(tmp_path, monkeypatch):
    # #3908 の r2-5: 工程の始まりの中では、条件の判定と既定の起動の組み立てが同じ起点を 1 回だけ求める。範囲の外では毎回求める
    calls: list[list[str]] = []

    def runner(args: list[str], cwd: Path | None) -> Completed:
        calls.append(args)
        return Completed(0, "0" * 40 + "\n", "")

    monkeypatch.setattr(Git, "remote", lambda self: "origin")
    git = Git(tmp_path, runner)
    with command.base_refs_once():
        assert command.base_ref(git, "develop") == _remote("origin/develop")
        assert command.base_ref(Git(tmp_path / ".", runner), "develop") == _remote("origin/develop")
    assert len(calls) == 1
    assert command.base_ref(git, "develop") == _remote("origin/develop") and len(calls) == 2


def test_the_sprint_range_takes_the_merge_base_with_the_full_name_of_the_tracking_branch(repo, monkeypatch):
    # 工程の条件 code_in_diff の起点も同じ関数（#4634 の決定 2）。短い名前だと同じ名前のタグが選ばれる
    _sprint_branch_repo(repo)
    _git(repo, "update-ref", "refs/remotes/origin/develop", "HEAD")
    asked: list[tuple[str, str]] = []
    monkeypatch.setattr(Git, "merge_base", lambda self, a, b: asked.append((a, b)) or "0" * 40)
    command._sprint_range({"worktree": str(repo), "branch": "sprint/s1"}, repo)
    assert asked == [("refs/remotes/origin/develop", "sprint/s1")]
