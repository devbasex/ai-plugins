"""修正の push（#2440）。

強制の push はしない。拒まれたら（non-fast-forward・fetch first）origin の先頭をマージして自分の未送信のコミットを
載せ直し、1 回だけ送り直す。載せ直しで衝突したらマージを取り消して `diverged` と衝突したファイルを返す。
送り直しも拒まれたら `rejected_twice` を返す（worktree はマージした後のまま。次の流し直しの同期が合わせる）。
pre-push の hook などほかの理由の失敗は `git.GitError` のまま呼び手へ返す。
"""

from __future__ import annotations

import re
from typing import Any, NamedTuple, Optional

from ndf.adapters import git, git_remote
from ndf.core.converge import worktree

# 先に別の push が入ったときの git の拒否のマーカー
_REJECTED = re.compile(r"\[rejected\]|non-fast-forward|fetch first|\(stale info\)")
# 理由
NOT_ANCESTOR = "not_ancestor"
DIVERGED = "diverged"
REJECTED_TWICE = "rejected_twice"
OUTSIDE_BOUNDARY = "outside_boundary"
# `fetch --porcelain` の無い Git（2.41 未満）で、確かめた URL から取得した先頭を置く参照（`refs/worktree/` は作業場所ごとで、ほかのセッションの取得と取り合わない）
FETCHED_REF = "refs/worktree/push-target"


class FixedRange(NamedTuple):
    """送ってよいコミットの範囲 `base..sha`（#4912）。送るのは `sha`。"""

    base: str
    sha: str


def sends_only_to(g: git.Git, remote: str, repo: str) -> bool:
    """リモート `remote` への push の送り先が、すべて `repo` と確かめられるか。"""
    try:
        targets = g.push_repos(remote)
    except git.GitError:
        targets = []
    return bool(targets) and all(t is not None and t.lower() == repo.lower() for t in targets)


class PushResult(NamedTuple):
    """push の結果。`rebased` はマージしたか、`origin_head` はマージした origin の先頭、`head` は送った（送ろうとした）コミット。
    理由が `OUTSIDE_BOUNDARY` なら、`conflicts` は範囲の外のコミット。"""

    ok: bool
    rebased: bool
    origin_head: Optional[str]
    head: Optional[str]
    reason: Optional[str]
    conflicts: tuple[str, ...]


def _push(g: git.Git, head_branch: str, remote: str, source: str, only: tuple[str, ...]) -> git.Completed:
    return g.runner(["push", *only, "--", remote, f"{source}:{git.HEADS}{head_branch}"], g.cwd)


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


def _fetch_from(g: git.Git, url: str, head_branch: str) -> str:
    """確かめた URL から PR のブランチを取得し、その先頭を返す。リモートとの通信は Git のバージョンによらず 1 回。

    SHA は取得の出力から読む。`fetch --porcelain` の無い Git（2.41 未満）だけ、作業場所ごとの参照へ取得して読み直す
    （`git_remote.fetch_ref` の代わりの経路は通信が 2 回になる）。"""
    ref = f"{git.HEADS}{head_branch}"
    fetched = git_remote.fetch_porcelain(g, url, ref)
    if fetched is not None:
        return fetched
    done = g.fetch(url, f"+{ref}:{FETCHED_REF}")
    if done.returncode != 0:
        raise git.GitError(f"載せ直す先頭（{head_branch}）の取得に失敗: {git.mask_urls(done.stderr.strip())}")
    return g.rev_parse(FETCHED_REF)


def _rebase_onto_origin(g: git.Git, head_branch: str, remote: str, to: Optional[str]) -> tuple[str, tuple[str, ...]]:
    """origin の先頭をマージ、自分のコミットを載せ直す。衝突したら取り消して衝突したファイルを返す。`to` があればその URL から取得する。"""
    origin_head = _fetch_from(g, to, head_branch) if to is not None else worktree.fetch_head(g, head_branch, remote)
    done = g.runner(["rebase", origin_head], g.cwd)
    if done.returncode == 0:
        return origin_head, ()
    conflicts = worktree.conflicted_files(g)
    g.run("rebase", "--abort")
    return origin_head, conflicts


def within(g: git.Git, reported: Any, last: str) -> bool:
    """修正担当が報告したコミットが、送るコミット `last` の履歴にあるか。報告が空なら照らすものが無いので真。`last` と同じ SHA なら
    git を起動しない。報告されたコミットが手元に無いなど、照らせなければ `git.GitError`（扱いは呼び手が決める）。"""
    if not (isinstance(reported, str) and reported) or reported == last:
        return True
    return g.is_ancestor(reported, last)


def push_fix(
    g: git.Git, head_branch: str, fix_commit: Optional[str], *, fixed: Optional[FixedRange] = None, to: Optional[str] = None
) -> PushResult:
    """修正を PR のブランチへ送る。`fix_commit`（修正担当が報告したコミット）は HEAD の祖先でなければ送らない。

    `fixed` を渡すと HEAD でなくその `sha` を送る。拒まれて載せ直したときは、その範囲の載せ直しだけであることを確かめ、
    ほかのコミットが混ざれば送らずに `OUTSIDE_BOUNDARY` を返す。

    `to`（`git_remote.push_url` で確かめた URL）を渡すと、送信も拒まれた後の取得もその URL で行い、リモートの設定を読み直さない。
    利用者の設定が足すタグとサブモジュールも送らない。
    """
    if not within(g, fix_commit, "HEAD" if fixed is None else fixed.sha):
        return PushResult(False, False, None, None, NOT_ANCESTOR, ())
    head = g.rev_parse("HEAD") if fixed is None else fixed.sha
    remote = (
        to if to is not None else g.remote()
    )  # エントリポイントで 1 回だけ求める（送り直しの経路で `git worktree list` を打ち直さない）
    only = git_remote.ONLY_THE_REF if to is not None else ()
    first = _push(g, head_branch, remote, "HEAD" if fixed is None else head, only)
    if first.returncode == 0:
        return PushResult(True, False, None, head, None, ())
    _rejected_or_raise(first)
    origin_head, conflicts = _rebase_onto_origin(g, head_branch, remote, to)
    if conflicts:
        return PushResult(False, False, origin_head, head, DIVERGED, conflicts)
    head = g.rev_parse("HEAD")
    outside = _outside(g, fixed, origin_head, head) if fixed is not None else ()
    if outside:
        return PushResult(False, True, origin_head, head, OUTSIDE_BOUNDARY, outside)
    again = _push(g, head_branch, remote, "HEAD" if fixed is None else head, only)
    if again.returncode == 0:
        return PushResult(True, True, origin_head, head, None, ())
    _rejected_or_raise(again)
    return PushResult(False, True, origin_head, head, REJECTED_TWICE, ())
