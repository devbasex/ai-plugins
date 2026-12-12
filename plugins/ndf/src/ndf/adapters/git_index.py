"""インデックスを読み、利用者のインデックスに触れずにコミットを作る（`ndf.adapters.git` の行数の上限のため分けた）。

Issue の記録の移行（`issues_migrate`・`issues_refs`）と承認した文書の反映（`units_sync`）は、一時のインデックス
（`git_isolated.scratch_index`）で木を作り、`commit-tree` でコミットにして、HEAD が変わっていないときだけ進める。

`advance_worktree` は、ブランチ・利用者のインデックス・作業場所を、ブランチの切り替えと排他して一緒に進める（#5231）。
"""

from __future__ import annotations

import contextlib
import os
import subprocess
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path

from ndf.adapters.git import Git, GitError, _launch, mask_urls, nul_paths, repo_roots
from ndf.adapters.git_isolated import detached_env, git_with_env, scratch_index


def index_entries(git: Git, *pathspecs: str) -> list[tuple[str, str, str, str]]:
    """インデックスの `pathspecs` に当たるエントリの（モード・blob・ステージ・パス）を `git ls-files -s -z` の順に返す。git の起動は 1 回。

    パスは `os.fsdecode` で読む。`pathspecs` は git へそのまま渡す（空ならインデックスの全体）。"""
    out = []
    for rec in git.run_bytes("ls-files", "-s", "-z", "--", *pathspecs).split(b"\0"):
        if b"\t" in rec:
            meta, path = rec.split(b"\t", 1)
            mode, sha, stage = meta.decode().split(" ")
            out.append((mode, sha, stage, os.fsdecode(path)))
    return out


def unmerged_entries(git: Git) -> dict[tuple[str, str], tuple[str, str]]:
    """インデックスの衝突の項目。（パス, ステージの番号。2 はマージされる側、3 はマージする側）→（モード, オブジェクト）。"""
    found: dict[tuple[str, str], tuple[str, str]] = {}
    for line in nul_paths(git.run("ls-files", "-u", "-z")):
        meta, _, name = line.partition("\t")
        if name:
            mode, oid, stage = meta.split()
            found[name, stage] = (mode, oid)
    return found


def scratch_tree(git: Git, base: str, info: bytes, *options: str) -> str:
    """一時のインデックスに `base` のツリーを読み、`info`（`update-index <options> --index-info` の入力）を当てた木の id。

    `info` が空なら `update-index` を打たない。利用者のインデックスと作業場所には触れない。"""
    with tempfile.TemporaryDirectory() as td:
        scratch = scratch_index(git, Path(td) / "index")
        scratch.run_bytes("read-tree", base)
        if info:
            scratch.run_bytes("update-index", *options, "--index-info", stdin=info)
        return scratch.run_bytes("write-tree").decode().strip()


def commit_tree(git: Git, tree: str, *parents: str, message: str) -> str:
    """木 `tree` と親 `parents` のコミットを作り、その id を返す。ブランチは進めない。"""
    return git.run_bytes("commit-tree", *(w for p in parents for w in ("-p", p)), "-m", message, tree).decode().strip()


def move_head(git: Git, new: str, old: str, message: str, *, deref: bool = True) -> None:
    """HEAD が `old` のときだけ `new` へ進める（比べるのは `update-ref`）。`deref` が偽なら、指すブランチでなく HEAD 自体を書き換える。

    進められなければ（HEAD が `old` から動いたときも）`GitError`。"""
    moved = git.attempt("update-ref", *(() if deref else ("--no-deref",)), "-m", message, "HEAD", new, old)
    if moved.returncode != 0:
        raise GitError(mask_urls(f"HEAD を {old} から {new} へ進められない: {moved.stderr.strip()}"))


@contextlib.contextmanager
def _held_ref(git: Git, ref: str, new: str, old: str, message: str) -> Iterator[Callable[[], None]]:
    """`ref` を `old` から `new` へ進めるトランザクションを用意してロックを取り、確定する関数を渡す。確定せずに抜ければ取り消す。

    `ref` が `old` でなければ `GitError`。HEAD が `ref` を指していれば git は HEAD もロックするので、抜けるまで `git switch` も
    `git commit` も HEAD を動かせない。このプロセスが途中で終わっても、入力が閉じた `update-ref` が取り消してロックを外す。
    """
    pipe = subprocess.PIPE
    args = ["update-ref", "-m", message, "--stdin"]
    # 標準エラーは読まない（フックの出力でパイプが詰まらないように捨てる）。`bufsize=0` は、送り残しを持たないため
    proc: subprocess.Popen[bytes] = _launch(
        subprocess.Popen, args, git.cwd, git.env, stdin=pipe, stdout=pipe, stderr=subprocess.DEVNULL, bufsize=0
    )
    with proc:
        assert proc.stdin is not None and proc.stdout is not None
        stdin, stdout = proc.stdin, proc.stdout

        def send(lines: str, *replies: bytes) -> None:
            try:
                stdin.write(os.fsencode(lines))
                said = [stdout.readline().strip() for _ in replies]
            except OSError as exc:
                raise GitError(f"git update-ref とやり取りできない: {exc}") from None
            if said != list(replies):
                raise GitError(f"{ref} を {old} から {new} へ進められない")

        send(f"start\nupdate {ref} {new} {old}\nprepare\n", b"start: ok", b"prepare: ok")
        yield lambda: send("commit\n", b"commit: ok")


@contextlib.contextmanager
def _detached_git(git: Git, head: str) -> Iterator[Git]:
    """利用者のインデックスと作業場所を使い、HEAD だけを一時のディレクトリに別に持つ `Git`（`git_isolated.detached_env`）。"""
    here = repo_roots(git.workdir())
    try:
        with tempfile.TemporaryDirectory(prefix="ndf-advance-", ignore_cleanup_errors=True) as td:
            detached = git_with_env(git, detached_env(Path(td), here.git_dir, here.common, here.top, head))
            if (here.git_dir / "reftable").is_dir():
                detached.run_bytes("update-ref", "--no-deref", "HEAD", head)
            yield detached
    except OSError as exc:
        raise GitError(f"一時の git ディレクトリを用意できない: {exc}") from None


def _advance_files(detached: Git, commit: str) -> None:
    """インデックスと作業場所を `commit` へ進める。手元の変更か、無視対象を含む追跡していないファイルを上書きするなら、何も変えず `GitError`。"""
    # フックは起動しない。共有のインデックスと監視の常駐は git ディレクトリごとなので、一時の git ディレクトリでは使わない
    settings = ("-c", f"core.hooksPath={os.devnull}", "-c", "core.splitIndex=false", "-c", "core.fsmonitor=false")
    detached.run_bytes(*settings, "switch", "-q", "--no-overwrite-ignore", "--no-recurse-submodules", "--detach", commit)


def advance_worktree(git: Git, ref: str, new: str, old: str, message: str) -> None:
    """作業場所が `ref`（`refs/heads/<ブランチ>`）の `old` にいるときだけ、ブランチ・インデックス・作業場所を `new` へ進める。

    ブランチを確かめてから反映を終えるまでロックを持つので、途中でブランチは切り替わらない。無視対象のファイルの上書きは、作業場所を
    更新する `git switch` 自身が断る。`read-tree -m -u` は無視対象を上書きし、`merge --ff-only` は自分で HEAD のロックを取るので
    使えない。進められなければ `GitError`。
    """
    with _held_ref(git, ref, new, old, message) as commit, _detached_git(git, old) as detached:
        if git.attempt("symbolic-ref", "-q", "HEAD").stdout.strip() != ref:
            raise GitError(f"作業場所が {ref} をチェックアウトしていない")
        _advance_files(detached, new)
        try:
            commit()
        except GitError:
            _advance_files(detached, old)
            raise
