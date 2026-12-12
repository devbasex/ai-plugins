"""PR の head から切り離した（detached の）作業場所の用意・同期・片付け（#4912）。

cross-refactoring の書き込み用の作業場所と、cross-review がチェックアウト中でないブランチの PR を読む専用の作業場所が使う。
登録・lock・同期の部品は `worktree` が持つ。

`sync_clean` は専用の作業場所だけの同期である。作業場所でコミットを作るのは修正担当だけなので、利用者の作業場所の同期
（`worktree.sync_worktree`）と違って止まらず、載せ直さない残りを保存してから PR の先頭へ合わせる。
"""

from __future__ import annotations

import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Optional

from ndf.adapters import git, git_untracked
from ndf.core import places
from ndf.core.converge import worktree

# 載せ直さない残りを保存するディレクトリの中の名前
DIRTY_NAME = "uncommitted.diff"
COMMITS_DIR, UNTRACKED_DIR = "commits", "untracked"
# `git format-patch` が載せないマージのコミットの変更
MERGED_NAME = "merged.diff"
# 保存する差分の形（バイナリも戻せる）
BINARY_DIFF = ("--binary", *git.FIXED_DIFF)
# `git rebase` の途中を表す、管理情報のディレクトリの名前
REBASE_DIRS = ("rebase-merge", "rebase-apply")


def detached_workspace(repo: git.Git, root: Path, head: str, *, tool: str, pr: int) -> git.Git:
    """`root` の作業場所を `head` から detached で作り、作業のキー（`tool`・`pr`）の lock を掛ける。在れば登録と lock を確かめて使い回す。

    在って登録が消えていれば `worktree.WorktreeUnregistered`、`repo` の登録に同じキーの lock が無ければ `worktree.NotOwned`
    （同期が中身を消すので、NDF が作ったものだけを使う）。
    """
    if worktree.resumable(root):
        if not made_by_ndf(repo, root, tool=tool, pr=pr):
            raise worktree.NotOwned(f"{root} は {worktree.lock_reason(tool, pr)} のために作った作業場所でない。移してから流し直す")
    else:
        root.parent.mkdir(parents=True, exist_ok=True)
        repo.run("worktree", "add", "--detach", str(root), head)
        worktree.lock_review_worktree(repo, root, tool, pr)
    return git.Git(root)


def made_by_ndf(repo: git.Git, root: Path, *, tool: str, pr: int) -> bool:
    """`root` が、作業のキー（`tool`・`pr`）の lock を掛けて `repo` に登録した作業場所か。

    `root` の `.git` が指す管理情報から読む。登録の一覧のパスだけで見ると、古い登録を残したまま通常の clone に置き換わった
    場所を、NDF が作ったものと読む。
    """
    gitdir = worktree.registration(root).gitdir.resolve()
    if gitdir.parent.parent != places.common_dir(repo.workdir()):
        return False
    try:
        back = (gitdir / "gitdir").read_text(encoding="utf-8").strip()
        lock = (gitdir / "locked").read_text(encoding="utf-8").strip()
    except OSError:  # noqa: NDF401 ファイル: lock が無ければ、NDF が作ったと確かめられない
        return False
    return (gitdir / back).resolve() == (root / ".git").resolve() and worktree.parse_holder(lock).key == worktree.lock_reason(tool, pr)


def release_workspace(repo: git.Git, root: Path) -> worktree.Release:
    """作業場所を片付ける。無ければ何もしない。外せなければ理由を返す（利用者の lock・残った変更）。"""
    return worktree.release(repo, root) if root.exists() else worktree.Release(True, None)


def _undo_unfinished(g: git.Git) -> None:
    """止まった rebase を取り消し、ブランチに居れば HEAD を切り離す（先頭へ合わせるときに、そのブランチを動かさない）。"""
    gitdir = worktree.registration(g.workdir()).gitdir
    if any((gitdir / name).is_dir() for name in REBASE_DIRS):
        g.run("rebase", "--abort")
    if (gitdir / "HEAD").read_text(encoding="utf-8").startswith("ref:"):
        detached = g.checkout_detached("HEAD")
        if detached.returncode != 0:
            raise git.GitError(f"作業場所の HEAD を切り離せない: {detached.stderr.strip()}")


def _new_leftover(keep: Path) -> Path:
    """残りを保存する新しいディレクトリ `<keep>/<日時>`（同じ時刻なら番号を足す）。"""
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    n, path = 0, keep / stamp
    while path.exists():
        n += 1
        path = keep / f"{stamp}-{n}"
    path.mkdir(parents=True)
    return path


def _copy(source: Path, target: Path) -> None:
    """未追跡のファイル（リンクはリンクのまま。入れ子のリポジトリは中ごと）を写す。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    if source.is_dir() and not source.is_symlink():
        shutil.copytree(source, target, symlinks=True)
    else:
        shutil.copy2(source, target, follow_symlinks=False)


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def _save_commits(g: git.Git, tip: str, before: str, into: Path) -> None:
    """`tip` に無い `before` までのコミットを保存する。"""
    g.run("format-patch", "-q", *BINARY_DIFF, "-o", str(into / COMMITS_DIR), f"{tip}..{before}")
    if g.run("rev-list", "--merges", "-n", "1", f"{tip}..{before}").strip():
        g.run("diff", *BINARY_DIFF, f"--output={into / MERGED_NAME}", f"{tip}...{before}")


def _commit_range(g: git.Git, fixed: tuple[str, str]) -> Optional[tuple[str, str]]:
    """`fixed`（始まりと最後のコミットの完全な SHA）をそのまま返す。どちらかが無いか、最後が始まりの子孫でなければ None。"""
    try:
        return fixed if g.is_ancestor(*fixed) else None
    except git.GitError:  # noqa: NDF401 外部コマンド: コミットが無ければ載せ直さず、残りとして保存する
        return None


def _has_extra(g: git.Git, tip: str, before: str, known: Optional[tuple[str, str]]) -> bool:
    """`tip` に無い `before` までのコミットに、載せ直す範囲 `known` の外のものがあるか（最初の 1 件で終える）。

    範囲の最後が `before` なら、外にあるのは範囲の始まりまでのコミットだけである。違えば `before` そのものを見る
    （`before` が範囲の途中なら範囲の中でも真になるが、保存が 1 つ増えるだけで失うものは無い）。
    """
    if before == tip:
        return False
    upto = known[0] if known is not None and known[1] == before else before
    return bool(g.run("rev-list", "-n", "1", upto, f"^{tip}").strip())


def _replay(g: git.Git, tip: str, start: str, last: str) -> Optional[int]:
    """`tip` に合わせた作業場所へ、`start..last` のうち `tip` に無いコミットを載せ直した数。載せ直せなければ `tip` へ戻して None。"""
    if g.run("rev-list", "--merges", "-n", "1", last, f"^{tip}", f"^{start}").strip():
        return None  # 載せ直すとマージで足した変更が消える
    own = worktree.own_commits(g, tip, last, start)
    if not own:
        return 0  # 同じ変更が先頭にある（前の起動が送り終えている）
    if worktree.replay(g, own).returncode == 0:
        return len(own)
    g.run("reset", "--hard", tip)
    return None


def sync_clean(
    g: git.Git,
    head_branch: str,
    remote: str,
    keep: Path,
    *,
    base_branch: Optional[str] = None,
    fixed: Optional[tuple[str, str]] = None,
) -> worktree.SyncResult:
    """専用の作業場所 `g` を PR のブランチの先頭へ合わせる。止まらずに、残りを保存するか載せ直す。

    `fixed`（記録のある、送れなかった修正の始まりと最後のコミットの完全な SHA）があれば、その範囲の先頭に無いコミットだけを先頭の上へ載せ直す
    （`replayed` がその数）。範囲の前にあるコミット（PR の履歴から外したものなど）と、後に積まれたコミットは載せ直さない。
    載せ直さないコミット・追跡ファイルの未コミットの変更・未追跡のファイルは、`keep` の下の日時のディレクトリへ保存して外す。
    無視するファイルは、先頭が追跡するパスと重なるものだけを保存して外し、ほかは残す。`base` は同じ取得で得た
    `base_branch` の先頭。残りが無く HEAD が先頭と同じなら、何も書き換えない。
    """
    _undo_unfinished(g)
    tip, base = worktree.fetch_tips(g, head_branch, remote, base_branch)
    before, top = g.rev_parse("HEAD"), g.workdir()
    dirty = worktree.dirty_tracked(g)
    known = _commit_range(g, fixed) if fixed is not None else None
    extra = _has_extra(g, tip, before, known)
    others = git_untracked.untracked_paths(g)
    loose = git_untracked.untracked_paths(g, ignored=False) if others else []
    rewinds = before != tip or bool(dirty)
    blocking = git_untracked.untracked_in_the_way(g, tip) if others and rewinds else []
    saved: list[Path] = []

    def leftover() -> Path:
        if not saved:
            saved.append(_new_leftover(keep))
        return saved[0]

    if dirty:
        g.run("diff", "HEAD", *BINARY_DIFF, f"--output={leftover() / DIRTY_NAME}")
    for name in dict.fromkeys([*blocking, *(p for p in loose if not p.endswith("/"))]):
        _copy(top / name, leftover() / UNTRACKED_DIR / name)
    for name in blocking:
        _remove(top / name)
    if extra:
        _save_commits(g, tip, before, leftover())
    if rewinds:
        g.run("reset", "--hard", tip)
    if loose:
        g.run("clean", "-q", "-fd")
    replayed = _replay(g, tip, *known) if known is not None else 0
    if replayed is None and known is not None:
        _save_commits(g, tip, known[1], leftover())
    return worktree.SyncResult(before, g.rev_parse("HEAD") if replayed else tip, 0 if replayed is None else replayed, (), tip, base)
