"""インデックスを読み、利用者のインデックスに触れずにコミットを作る（`ndf.adapters.git` の行数の上限のため分けた）。

Issue の記録の移行（`issues_migrate`・`issues_refs`）と承認した文書の反映（`units_sync`）は、一時のインデックス
（`git_isolated.scratch_index`）で木を作り、`commit-tree` でコミットにして、HEAD が変わっていないときだけ進める。
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Optional

from ndf.adapters.git import MERGE_HEAD, Git, GitError, mask_urls, nul_paths
from ndf.adapters.git_isolated import INDEX_FILE, git_with_env


def unmerged_entries(git: Git) -> dict[tuple[str, str], tuple[str, str]]:
    """インデックスの衝突の項目。（パス, ステージの番号。2 はマージされる側、3 はマージする側）→（モード, オブジェクト）。"""
    return _stages(git, "-u")


def conflicted_paths(git: Git) -> set[str]:
    """進行中のマージで衝突したファイル。解いて `git add` したものも含む。マージの途中でなければ空。"""
    if git.commit_or_none(MERGE_HEAD) is None:  # 解いた記録はコミットの後も残る
        return set()
    return {path for path, _ in (*_stages(git, "-u"), *_stages(git, "--resolve-undo"))}


def _stages(git: Git, option: str) -> dict[tuple[str, str], tuple[str, str]]:
    found: dict[tuple[str, str], tuple[str, str]] = {}
    for line in nul_paths(git.run("ls-files", option, "-z")):
        meta, _, name = line.partition("\t")
        if name:
            mode, oid, stage = meta.split()
            found[name, stage] = (mode, oid)
    return found


def commit_tree(git: Git, tree: str, *parents: str, message: str) -> str:
    """木 `tree` と親 `parents` のコミットを作り、その id を返す。ブランチは進めない。"""
    return git.run_bytes("commit-tree", *(w for p in parents for w in ("-p", p)), "-m", message, tree).decode().strip()


def commit_file(git: Git, base: Optional[str], path: str, text: str, message: str) -> str:
    """`base`（None なら空）の木のファイル `path` を `text` に替えただけのコミットを作り、その id を返す。

    一時のインデックスで作り、利用者のインデックス・作業中のファイル・ブランチを変えない。"""
    with tempfile.TemporaryDirectory() as folder:
        staged = git_with_env(git, {INDEX_FILE: str(Path(folder) / "index")})
        if base is not None:
            staged.run_bytes("read-tree", base)
        blob = staged.run_bytes("hash-object", "-w", "--stdin", stdin=text.encode("utf-8")).decode().strip()
        staged.run_bytes("update-index", "--add", "--cacheinfo", f"100644,{blob},{path}")
        tree = staged.run_bytes("write-tree").decode().strip()
        return commit_tree(staged, tree, *([base] if base is not None else []), message=message)


def move_head(git: Git, new: str, old: str, message: str, *, deref: bool = True) -> None:
    """HEAD が `old` のときだけ `new` へ進める（比べるのは `update-ref`）。`deref` が偽なら、指すブランチでなく HEAD 自体を書き換える。

    進められなければ（HEAD が `old` から動いたときも）`GitError`。"""
    moved = git.attempt("update-ref", *(() if deref else ("--no-deref",)), "-m", message, "HEAD", new, old)
    if moved.returncode != 0:
        raise GitError(mask_urls(f"HEAD を {old} から {new} へ進められない: {moved.stderr.strip()}"))
