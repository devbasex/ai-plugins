"""レビューするブランチがチェックアウト中のブランチと違う起動（分けた設計 PR）の、専用の作業場所（#4912）。

利用者の作業場所で同期して HEAD を送ると、スプリントブランチや手元にだけあるコミットが設計 PR へ公開される。そのため、同期・
レビュー・修正・push は PR の head から作った専用の作業場所（PR の保存先の `WORK_NAME`）で行い、利用者の作業場所には起動の間
触れない。終えるときに、確かめた PR の head へ利用者の作業場所をそろえる。

専用の作業場所は同じ PR の起動のあいだ使い回し、PR の保存先と一緒に消える（`store.sweep`）。
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple, Optional

from ndf import cli
from ndf.adapters import git
from ndf.adapters.git_untracked import untracked_in_the_way
from ndf.core.converge import workspace, worktree
from ndf.domains.crossreview import store
from ndf.domains.crossreview.settings import DriveStopped, RunConfig

TOOL = cli.tool_of(f"{__package__}.cli")
# 無視するファイルの上書きを断る `git merge` の引数（早送りにだけ効く。git 2.53 で確かめた。マージは先に重なりを調べる）
NO_OVERWRITE = "--no-overwrite-ignore"


class Space(NamedTuple):
    """専用の作業場所で動く起動。`cfg` は作業場所を差し替えた設定、`user` は利用者の作業場所。"""

    cfg: RunConfig
    user: git.Git
    remote: str


def _open_or_make(user: git.Git, cfg: RunConfig, remote: str, root: Path) -> None:
    # 最初の 1 回だけ取得する（手元のコミットから作ると、次の同期が前の起動の残りと読む）
    head = "" if root.exists() else worktree.fetch_head(user, cfg.branch, remote)
    workspace.detached_workspace(user, root, head, tool=TOOL, pr=cfg.pr)


def _clear(user: git.Git, root: Path, keep: Path) -> None:
    """使えない作業場所を除く。登録の無いディレクトリは消さずに `keep` へ移す。"""
    if root.exists():
        keep.mkdir(parents=True, exist_ok=True)
        root.rename(keep / f"{root.name}-{datetime.now(UTC).strftime('%Y%m%dT%H%M%S%fZ')}")
    worktree.sweep_orphans(user)


def prepare(cfg: RunConfig) -> Optional[Space]:
    """レビューするブランチがチェックアウト中のブランチと違えば、専用の作業場所を用意する（同じなら None）。作れなければ
    1 回だけ作り直し、それでも作れなければ `DriveStopped`。"""
    user = git.Git(cfg.worktree)
    if user.head_name() == cfg.branch:
        return None
    remote, root = user.remote(), store.work_path(cfg.state_dir, cfg.pr)
    try:
        try:
            _open_or_make(user, cfg, remote, root)
        except (git.GitError, worktree.WorktreeUnregistered, worktree.LockFailed):
            _clear(user, root, store.leftover_path(cfg.state_dir, cfg.pr))
            _open_or_make(user, cfg, remote, root)
    except (git.GitError, worktree.WorktreeUnregistered, worktree.LockFailed, OSError) as exc:
        raise DriveStopped("precondition", f"{cfg.branch} をレビューする専用の作業場所 {root} を作れない: {exc}") from exc
    return Space(replace(cfg, worktree=root, isolated=True), user, remote)


def settle(space: Space, reviewed: Optional[str], passed: bool) -> Optional[str]:
    """利用者の作業場所を、この起動で確定した PR の head へそろえる。そろえなければ、作業場所を動かさずに理由を返す。

    `reviewed` はレビューした HEAD（無ければ何もしない）。確定した head は、リモートの先頭と専用の作業場所の HEAD が同じ SHA で、
    レビューが通った起動（`passed`）ではレビューした HEAD とも同じと確かめた値である。通らずに終えた起動は、最後の修正が
    レビューを経ていないことがあるので、レビューした HEAD と比べない。
    """
    if reviewed is None:
        return None
    branch, own = space.cfg.branch, git.Git(space.cfg.worktree)
    try:
        head, tip = own.rev_parse("HEAD"), own.remote_head(space.remote, branch)
        if tip != head or (passed and reviewed != head):
            return (
                f"レビューの途中で {branch} が進んだか、修正を送れていないので、作業場所をそろえない（レビューした HEAD {reviewed}・"
                f"リモートの先頭 {tip or '無し'}・レビューの作業場所の HEAD {head}）。再実行すると今の先頭からレビューする"
            )
        return _align(space.user, branch, head)
    except git.GitError as exc:
        return f"{branch} の先頭を確かめて作業場所をそろえることができない: {exc}"


def _align(user: git.Git, branch: str, head: str) -> Optional[str]:
    """利用者の作業場所を `head` へ早送りし、手元にだけあるコミットがあれば `head` をマージする。できなければ元のまま理由を返す。"""
    mine = user.rev_parse("HEAD")
    if mine == head:
        return None
    where = f"作業場所 {user.workdir()} を {branch} の {head} へそろえられない"
    dirty = worktree.dirty_tracked(user)
    if dirty:
        return f"{where}。未コミットの変更がある: {', '.join(dirty)}"
    blocked = untracked_in_the_way(user, head, since=mine)
    if blocked:
        return f"{where}。追跡していないファイルを上書きする: {', '.join(blocked)}"
    if user.is_ancestor(mine, head):
        done = user.merge_ff(head, NO_OVERWRITE)
        return None if done.returncode == 0 else f"{where}: {done.stderr.strip()}"
    done = user.attempt("merge", "-q", "-m", f"{branch} のレビューの直しをマージする", NO_OVERWRITE, git.END_OF_OPTIONS, head)
    if done.returncode == 0:
        return None
    conflicts = worktree.conflicted_files(user)
    user.attempt("merge", "--abort")
    return f"{where}。手元のコミットと衝突する: {', '.join(conflicts)}" if conflicts else f"{where}: {done.stderr.strip()}"
