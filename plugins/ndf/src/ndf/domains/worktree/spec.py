"""確定仕様化の作業場所（`spec/<課題の番号>-<主題>` の worktree とブランチ）の判定と削除（#4050 の決定 19）。

確定仕様化はクリーンアップの後ろで、基のブランチから作った自分の worktree で動くので、自分で片付ける。消してよいのは次の 2 つだけである。

1. ブランチの Pull Request がマージ済みで、ローカルのブランチの先頭がその PR の `headRefOid` と同じ（スカッシュマージでも、
   マージした PR に無いローカルのコミットが無い）
2. Pull Request が無く、ブランチに基のブランチに無いコミットが 1 つも無い（`git merge-base --is-ancestor <ブランチ> <ref>` が真）

マージ済みかを Git の祖先関係（`git branch -d`）で決めない。merge queue のスカッシュマージでは先頭が基のブランチの祖先にならないためである。
消すと決めた後は、中身が基のブランチか PR にあるので `git branch -D` で消す。
"""

from __future__ import annotations

from typing import Optional

from ndf.adapters.git import Git, GitError
from ndf.adapters.github import Pull
from ndf.domains.worktree import removal, repo
from ndf.domains.worktree.cleanup import Outcome, PullReader
from ndf.domains.worktree.cleanup_decide import KEEP_AHEAD, KEEP_DIRTY, KEEP_NEWER, KEEP_OPEN, KEEP_UNMERGED, REMOVE

__all__ = ["KEEP_AHEAD", "KEEP_NEWER", "REMOVE", "remove_spec", "spec_verdict"]

MERGED, OPEN, CLOSED = "MERGED", "OPEN", "CLOSED"


def spec_verdict(ahead: bool, dirty: bool, pull: Optional[tuple[str, str]], local_head: str) -> str:
    """`REMOVE` か止める理由の 1 語。`pull` は PR の `state`（`MERGED`・`OPEN`・`CLOSED`）と `headRefOid`（PR が無ければ None）。

    テンプレートのクリーンアップ・再試行の判定・中止の経路がこれだけを使う。
    """
    if dirty:
        return KEEP_DIRTY
    if pull is None:
        return KEEP_AHEAD if ahead else REMOVE
    state, head = pull
    if state == OPEN:
        return KEEP_OPEN
    if state != MERGED:
        return KEEP_UNMERGED
    return REMOVE if head == local_head else KEEP_NEWER


def _pull_state(p: Pull) -> tuple[str, str]:
    return (MERGED if p.merged else OPEN if p.state == "open" else CLOSED, p.head_sha)


def _has_own_commits(main: Git, branch: str, ref: str) -> bool:
    """ブランチに `ref` に無いコミットがあるか。`ref` が無いか打てなければ、あるとみなす（消さない側へ倒す）。"""
    return main.attempt("merge-base", "--is-ancestor", branch, ref).returncode != 0


def _remove_spec_worktree(main: Git, item: repo.Worktree, merge: str) -> Outcome:
    def remove() -> Optional[str]:
        try:
            main.run("worktree", "remove", str(item.path))  # --force を付けない（未コミットの変更があれば git が断る）
        except GitError as exc:
            return f"worktree を消せなかった: {exc}"
        return None

    got = removal.remove_evacuating(main, item, merge, remove)
    if not got.removed:
        why = got.closed or got.trash_error or "。".join(filter(None, [got.refused, got.back]))
        return Outcome(item.path, item.branch, REMOVE, note=str(why))
    done = main.attempt("branch", "-D", str(item.branch))
    note = "" if done.returncode == 0 else f"ブランチを消せなかった: {done.stderr.strip()}"
    return Outcome(item.path, item.branch, REMOVE, removed=True, branch_deleted=done.returncode == 0, note=note)


def remove_spec(main: Git, items: list[repo.Worktree], hub: PullReader, ref: str) -> list[Outcome]:
    """集めた確定仕様化の worktree を、`spec_verdict` が `REMOVE` のものだけ消す。`ref` は基のブランチの追跡参照で、取得はしない。

    PR は集めたブランチの分を 1 回で読み、`items` が空なら GitHub を読まない。止めたものは理由の語を `verdict` に載せる。
    """
    if not items:
        return []
    pulls = hub.pulls_by_head(sorted({str(i.branch) for i in items if i.branch is not None}))
    out: list[Outcome] = []
    for item in items:
        branch = str(item.branch)
        dirty = item.path.is_dir() and bool(repo.dirty_paths(Git(item.path), untracked=True))
        newest = pulls[branch][0] if pulls.get(branch) else None  # pulls_by_head は新しい順
        verdict = spec_verdict(_has_own_commits(main, branch, ref), dirty, None if newest is None else _pull_state(newest), item.head)
        merge = "" if newest is None else newest.merge_sha
        out.append(_remove_spec_worktree(main, item, merge) if verdict == REMOVE else Outcome(item.path, item.branch, verdict))
    return out
