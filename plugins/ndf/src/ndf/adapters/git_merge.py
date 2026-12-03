"""2 つのコミットをメモリの上でマージしたツリー（`ndf.adapters.git` の行数の上限のため分けた）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ndf.adapters.git_parse import FULL_SHA, GitError, decode_output

if TYPE_CHECKING:
    from ndf.adapters.git import Git


def merged_tree(g: Git, ours: str, theirs: str) -> tuple[str, tuple[str, ...]]:
    """`ours` と `theirs` をメモリの上でマージしたツリーと、衝突したファイル。作業場所と index は変えない。終了コード 1 は衝突の
    ほか解決できない参照でも返るので、ツリーの ID が出たかで見分ける。`git merge-tree --write-tree` は git 2.38 以降が要る。
    `crossreview` の行単位の帰属と、まとめの PR の版数の確かめ（`land`）が共有する。"""
    why = "git merge-tree --write-tree でマージ先のマージを差し引けない（git は 2.38 以降が要る）"
    try:
        raw = g.run_bytes("merge-tree", "--write-tree", "--name-only", "--no-messages", "-z", ours, theirs, codes=(0, 1))
        tree, *conflicted = decode_output(raw).split("\0")
        if not FULL_SHA.match(tree):
            raise GitError(f"{ours} と {theirs} をマージしたツリーが出ない")
    except GitError as exc:
        raise GitError(f"{why}。{g.run('version').strip()}: {exc}") from None
    return tree, tuple(dict.fromkeys(p for p in conflicted if p))
