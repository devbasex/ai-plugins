"""2 つのコミットをメモリの上でマージしたツリーと、そこから決める比較の起点（`ndf.adapters.git` の行数の上限のため分けた）。"""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple, Optional

from ndf.adapters.git_parse import FULL_SHA, GitError, decode_output

if TYPE_CHECKING:
    from ndf.adapters.git import Git


def merged_tree(g: Git, ours: str, theirs: str) -> tuple[str, tuple[str, ...]]:
    """`ours` と `theirs` をメモリの上でマージしたツリーと、衝突したファイル。作業場所と index は変えない。終了コード 1 は衝突の
    ほか解決できない参照でも返るので、ツリーの ID が出たかで見分ける。`git merge-tree --write-tree` は git 2.38 以降が必要である。
    `merged_start` と、まとめの PR の確かめが使う。"""
    why = "git merge-tree --write-tree でマージ先のマージを差し引けない（git は 2.38 以降が必要）"
    try:
        raw = g.run_bytes("merge-tree", "--write-tree", "--name-only", "--no-messages", "-z", ours, theirs, codes=(0, 1))
        tree, *conflicted = decode_output(raw).split("\0")
        if not FULL_SHA.match(tree):
            raise GitError(f"{ours} と {theirs} をマージしたツリーが出ない")
    except GitError as exc:
        raise GitError(f"{why}。{g.run('version').strip()}: {exc}") from None
    return tree, tuple(dict.fromkeys(p for p in conflicted if p))


class MergedStart(NamedTuple):
    """比較の起点。`tree` は起点とマージ先をマージしたツリー（ツリーの SHA か、`<コミット>^{tree}` の式。None なら起点のコミット
    そのもの）、`conflicted` は衝突したファイル。"""

    tree: Optional[str]
    conflicted: tuple[str, ...]


def left_out_end(g: Git, start: str, head: str, target: str, opened: bool) -> Optional[str]:
    """`start` から `head` までの差分から差し引く、マージ先の変更の終わりのコミット（`start` からこのコミットまでにマージ先で入った
    変更を差し引く）。差し引かなければ None。`target` は `head` とマージ先の先頭の merge-base、`opened` は PR がまだ開いていると呼び手が
    確かめたか。差分の生成（`merged_start`）と、cross-review のラウンドの記録・再利用が、この 1 つの規則を使う（PR 5577 の r5-4）。

    `target` が `start` かその祖先なら、`start` の後のマージは無い。`target` が `head` そのものになる履歴は、PR がマージ先へ入った
    後と、`start` の後に fast-forward でマージした直後の 2 つで、Git では見分けられないので、`opened` のときだけ `head` まで差し引く。
    このときは祖先の確かめを打たない（PR 5577 の r1-6）。
    """
    if target == head and target != start:
        return head if opened else None
    if target == start or g.is_ancestor(target, start):
        return None
    return target


def merged_start(
    g: Git, start: str, head: str, tip: str, target: Optional[str] = None, opened: bool = False, end: Optional[str] = None
) -> MergedStart:
    """`start` から `head` までの差分から、`start` より後にマージ先（先頭 `tip`）のマージで入った変更を除くための比較の起点（#4721 の
    決定 2）。`start` と `head` は完全な SHA で、`start` は `head` の祖先であること。`target` は求め済みの `head` と `tip` の
    merge-base、`opened` は PR がまだ開いていると呼び手が確かめたか。差し引く変更の終わりは `left_out_end` が決める。求め済みなら
    `end` に渡す（空文字列は差し引かない）。

    `head` まで差し引くときは、`start` が `head` の祖先なので自動マージの結果は `head` のツリーと決まり、`merge-tree` を打たない。
    """
    if end is None:
        end = left_out_end(g, start, head, target or g.merge_base(head, tip), opened) or ""
    if not end:
        return MergedStart(None, ())
    if end == head:
        return MergedStart(f"{head}^{{tree}}", ())
    return MergedStart(*merged_tree(g, start, end))
