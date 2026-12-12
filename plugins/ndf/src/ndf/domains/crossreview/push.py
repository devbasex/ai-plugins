"""修正の push（#2440）。

強制の push はしない。拒まれたら（non-fast-forward・fetch first）origin の先頭をマージして自分の未送信のコミットを
載せ直し、1 回だけ送り直す。載せ直しで衝突したらマージを取り消して `diverged` と衝突したファイルを返す。
送り直しも拒まれたら `rejected_twice` を返す（worktree はマージした後のまま。次の流し直しの同期が合わせる）。
pre-push の hook などほかの理由の失敗は `git.GitError` のまま呼び手へ返す。
"""

from __future__ import annotations

import re
from typing import NamedTuple, Optional

from ndf.adapters import git
from ndf.core.converge import worktree

# 先に別の push が入ったときの git の拒否のマーカー
_REJECTED = re.compile(r"\[rejected\]|non-fast-forward|fetch first|\(stale info\)")
# 理由
NOT_ANCESTOR = "not_ancestor"
DIVERGED = "diverged"
REJECTED_TWICE = "rejected_twice"
OUTSIDE_BOUNDARY = "outside_boundary"
UNCONFIRMED = "unconfirmed_remote"


class FixedRange(NamedTuple):
    """送ってよいコミットの範囲 `base..sha`（#4912）。送るのは `sha`。"""

    base: str
    sha: str


class Destination(NamedTuple):
    """送り先と確かめたリモート名と、そのリポジトリ（PR の head の `<所有者>/<リポジトリ>`。#4912）。"""

    remote: str
    repo: str


def sends_only_to(g: git.Git, to: Destination) -> bool:
    """リモートへの push の送り先が、すべて `to.repo` と確かめられるか。"""
    try:
        targets = g.push_repos(to.remote)
    except git.GitError:
        targets = []
    return bool(targets) and all(t is not None and t.lower() == to.repo.lower() for t in targets)


def _destination_holds(g: git.Git, to: Destination) -> bool:
    """載せ直す前の確かめ。取得元も `to.repo` で（別のリポジトリのコミットの上へ載せない）、送り先が変わっていないか。"""
    try:
        return g.remote_repo(to.remote).lower() == to.repo.lower() and sends_only_to(g, to)
    except git.GitError:  # noqa: NDF401 外部コマンド: 取得元を読めなければ、確かめられないとして送らない
        return False


class PushResult(NamedTuple):
    """push の結果。`rebased` はマージしたか、`origin_head` はマージした origin の先頭、`head` は送った（送ろうとした）コミット。
    理由が `OUTSIDE_BOUNDARY` なら、`conflicts` は範囲の外のコミット。"""

    ok: bool
    rebased: bool
    origin_head: Optional[str]
    head: Optional[str]
    reason: Optional[str]
    conflicts: tuple[str, ...]


def _push(g: git.Git, head_branch: str, remote: str, source: str = "HEAD") -> git.Completed:
    return g.runner(["push", "--", remote, f"{source}:{git.HEADS}{head_branch}"], g.cwd)


def _patch_ids(g: git.Git, base: str, sha: str) -> dict[str, str]:
    """`base..sha` のコミット → 変更の patch-id（周りの行は数えない。変更の無いコミットは含まない）。"""
    log = g.run_bytes("log", "-p", "-U0", *git.FIXED_DIFF, "--format=commit %H", git.END_OF_OPTIONS, f"{base}..{sha}")
    rows = (line.split() for line in g.run_bytes("patch-id", "--stable", stdin=log).decode("ascii").splitlines())
    return {commit: patch for patch, commit in rows}


def _outside(g: git.Git, allowed: FixedRange, base: str, sha: str) -> tuple[str, ...]:
    """載せ直した `base..sha` のうち、`allowed` の範囲のコミットの載せ直しでないもの。"""
    known = set(_patch_ids(g, *allowed).values())
    return tuple(commit for commit, patch in _patch_ids(g, base, sha).items() if patch not in known)


def _failed(done: git.Completed) -> git.GitError:
    return git.GitError(f"git push が失敗（終了コード {done.returncode}）: {done.stderr.strip()}")


def _rejected_or_raise(done: git.Completed) -> None:
    """失敗した push が先に入った別の push による拒否でなければ（hook などほかの理由）`git.GitError` を投げる。"""
    if not _REJECTED.search(done.stderr):
        raise _failed(done)


def _rebase_onto_origin(g: git.Git, head_branch: str, remote: str) -> tuple[str, tuple[str, ...]]:
    """origin の先頭をマージ、自分のコミットを載せ直す。衝突したら取り消して衝突したファイルを返す。"""
    origin_head = worktree.fetch_head(g, head_branch, remote)
    done = g.runner(["rebase", origin_head], g.cwd)
    if done.returncode == 0:
        return origin_head, ()
    conflicts = worktree.conflicted_files(g)
    g.run("rebase", "--abort")
    return origin_head, conflicts


def push_fix(
    g: git.Git, head_branch: str, fix_commit: Optional[str], *, fixed: Optional[FixedRange] = None, to: Optional[Destination] = None
) -> PushResult:
    """修正を PR のブランチへ送る。`fix_commit`（修正担当が報告したコミット）は HEAD の祖先でなければ送らない。

    `fixed` を渡すと HEAD でなくその `sha` を送る。拒まれて載せ直したときは、その範囲の載せ直しだけであることを確かめ、
    ほかのコミットが混ざれば送らずに `OUTSIDE_BOUNDARY` を返す。

    `to` を渡すと、設定を読み直さずにそのリモートへ送る。拒まれて載せ直す前に取得元と送り先を確かめ、違えば `UNCONFIRMED` を返す。
    """
    if fix_commit and not g.is_ancestor(fix_commit, "HEAD" if fixed is None else fixed.sha):
        return PushResult(False, False, None, None, NOT_ANCESTOR, ())
    head = g.rev_parse("HEAD") if fixed is None else fixed.sha
    remote = (
        to.remote if to is not None else g.remote()
    )  # エントリポイントで 1 回だけ求める（送り直しの経路で `git worktree list` を打ち直さない）
    first = _push(g, head_branch, remote, "HEAD" if fixed is None else head)
    if first.returncode == 0:
        return PushResult(True, False, None, head, None, ())
    _rejected_or_raise(first)
    if to is not None and not _destination_holds(g, to):
        return PushResult(False, False, None, head, UNCONFIRMED, ())
    origin_head, conflicts = _rebase_onto_origin(g, head_branch, remote)
    if conflicts:
        return PushResult(False, False, origin_head, head, DIVERGED, conflicts)
    head = g.rev_parse("HEAD")
    outside = _outside(g, fixed, origin_head, head) if fixed is not None else ()
    if outside:
        return PushResult(False, True, origin_head, head, OUTSIDE_BOUNDARY, outside)
    again = _push(g, head_branch, remote, "HEAD" if fixed is None else head)
    if again.returncode == 0:
        return PushResult(True, True, origin_head, head, None, ())
    _rejected_or_raise(again)
    return PushResult(False, True, origin_head, head, REJECTED_TWICE, ())
