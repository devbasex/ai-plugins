"""差分の起点を求める関数 `command.base_ref`（`ndf.progress.command`）。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import strategy_fixture

from ndf.adapters.git import Completed, Git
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


def test_base_ref_is_the_local_branch_or_the_remote_tracking_one(repo):
    # #3908 の決定 7: 差分の起点の規則（工程の条件 code_in_diff と同じ）を切り出したもの。
    # 手元に読めるブランチはその名前、読めなければ作業場所のリモート名を付けた参照
    _sprint_branch_repo(repo)
    assert command.base_ref(Git(repo), "develop") == "develop"
    assert command.base_ref(Git(repo), "release") == "origin/release"
    (repo / ".ndf" / "worktree.json").write_text(json.dumps({"version": 1, "remote": "upstream"}), encoding="utf-8")
    assert command.base_ref(Git(repo), "release") == "upstream/release"


def test_base_ref_is_resolved_once_while_a_stage_starts(tmp_path):
    # #3908 の r2-5: 工程の始まりの中では、条件の判定と既定の起動の組み立てが同じ起点を 1 回だけ求める。範囲の外では毎回求める
    calls: list[list[str]] = []

    def runner(args: list[str], cwd: Path | None) -> Completed:
        calls.append(args)
        return Completed(0, "0" * 40 + "\n", "")

    git = Git(tmp_path, runner)
    with command.base_refs_once():
        assert command.base_ref(git, "develop") == "develop"
        assert command.base_ref(Git(tmp_path / ".", runner), "develop") == "develop"
    assert len(calls) == 1
    assert command.base_ref(git, "develop") == "develop" and len(calls) == 2
