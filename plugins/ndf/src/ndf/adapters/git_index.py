"""インデックスを読み、利用者のインデックスに触れずにコミットを作る（`ndf.adapters.git` の行数の上限のため分けた）。

Issue の記録の移行（`issues_migrate`・`issues_refs`）と承認した文書の反映（`units_sync`）は、一時のインデックス
（`git_isolated.scratch_index`）で木を作り、`commit-tree` でコミットにして、HEAD が変わっていないときだけ進める。
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from ndf.adapters.git import Git, GitError, mask_urls, nul_paths
from ndf.adapters.git_isolated import scratch_index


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


def move_head(git: Git, new: str, old: str, message: str, *, deref: bool = True, ref: str = "HEAD") -> None:
    """`ref`（既定は HEAD）が `old` のときだけ `new` へ進める（比べるのは `update-ref`）。`deref` が偽なら、指すブランチでなく HEAD 自体を書き換える。

    `ref` にブランチの名前（`refs/heads/<ブランチ>`）を渡すと、HEAD が今どのブランチを指していても、そのブランチだけを進める。
    進められなければ（`ref` が `old` から動いたときも）`GitError`。"""
    moved = git.attempt("update-ref", *(() if deref else ("--no-deref",)), "-m", message, ref, new, old)
    if moved.returncode != 0:
        raise GitError(mask_urls(f"{ref} を {old} から {new} へ進められない: {moved.stderr.strip()}"))


def refresh_index(git: Git) -> None:
    """インデックスのファイルの情報を作業場所に合わせて更新する（`update-index -q --refresh`）。失敗しても何もしない。"""
    git.attempt("update-index", "-q", "--refresh")
