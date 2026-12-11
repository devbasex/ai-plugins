"""cross-refactoring の対象の PR とベースブランチの取得（`drive` から分けた。#4879）。`drive` を import しない。"""

from __future__ import annotations

from typing import NamedTuple

from ndf.adapters import git, github
from ndf.core.converge import worktree
from ndf.domains.crossrefactor.drive_types import DriveStopped, Ports, RunConfig


def base_of_pr(cfg: RunConfig, ports: Ports, repo: git.Git) -> str:
    """PR のマージ先のブランチ（`--base` がコミットのときだけ読む）。読めなければ、MVV を決められないので止める。"""
    try:
        return ports.github(repo).pull(cfg.pr).base_ref
    except github.GitHubError as exc:
        raise DriveStopped("precondition", f"PR #{cfg.pr} のマージ先のブランチを読めないので、MVV を決められない: {exc}") from exc


class Fetched(NamedTuple):
    """`fetch_both` の戻り値。"""

    head: str  # PR の先頭のコミット
    base_branch: str  # MVV を読むブランチ
    base_tip: str  # MVV を読むブランチの先頭のコミット
    diff_base: str  # 差分の起点のコミット


def fetch_both(cfg: RunConfig, ports: Ports, repo: git.Git) -> Fetched:
    """PR のブランチと MVV を読むブランチを 1 回で取得し、PR の先頭・MVV を読むブランチ・その先頭のコミット・差分の起点の
    コミットを返す。取得が進めるのはリモート追跡参照だけなので、差分の起点に手元のブランチの名前は使わない。"""
    remote = repo.remote()

    def fetch(branch: str) -> tuple[str, str]:
        return worktree.fetch_tips(repo, cfg.branch, remote, branch)

    (head, tip), base = worktree.fetch_base(repo, cfg.base, remote, fetch, lambda: base_of_pr(cfg, ports, repo))
    return Fetched(
        head=head,
        base_branch=base.branch,
        base_tip=tip,
        diff_base=base.commit if base.commit is not None else tip,
    )
