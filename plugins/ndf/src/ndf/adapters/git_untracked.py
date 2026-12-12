"""未追跡のファイルと、コミットが追跡するパスとの重なりを読む（`ndf.adapters.git` の行数の上限のため分けた）。"""

from __future__ import annotations

import os
import unicodedata
from typing import NamedTuple, Optional

from ndf.adapters.git import Git
from ndf.adapters.git_merge import merged_tree
from ndf.adapters.git_parse import nul_paths


def tracked_files(g: Git, commit: str) -> list[str]:
    """コミットのツリーの追跡ファイル。"""
    return nul_paths(g.run("ls-tree", "-r", "--name-only", "-z", commit))


def untracked_paths(g: Git, *paths: str, directories: bool = False) -> list[str]:
    """未追跡のパス（無視するものも含む）。`paths` を渡すと、その下だけ。入れ子のリポジトリは末尾が `/` になる。

    `directories` が真なら、未追跡のディレクトリは中を並べずディレクトリ 1 件（末尾が `/`。空のディレクトリも含む）で返す。
    """
    return nul_paths(g.run("ls-files", "--others", *(["--directory"] if directories else []), "-z", "--", *paths))


def untracked_in_the_way(g: Git, commit: str, since: Optional[str] = None) -> list[str]:
    """未追跡のファイル（ignored を含む）のうち、`commit` が追跡するパスと重なる（`commit` へ reset すると上書き・削除される）もの。

    `since` を渡すと、`since` との分岐点から `commit` までに足すか変えるパス（改名は新しいパス）だけと照らす。

    親子のパスも重なりとして数える（追跡されるファイルの親のディレクトリにある未追跡のファイル、未追跡のファイルの下に追跡されるパス）。
    マージと cherry-pick は無視するファイルを黙って上書きするので、収束ループの同期とロールバック（#4566）、開き直した設計の
    作り直し（#4520）が前に確かめる。
    """
    untracked = untracked_paths(g)
    if not untracked:
        return []
    changed = tracked_files(g, commit) if since is None else g.changed_files(since, commit, "--diff-filter=d")
    return _overlapping(g, untracked, changed)


class MergePreview(NamedTuple):
    """`merge_preview` の結果。`in_the_way` は上書きされる未追跡のファイル、`conflicted` はマージで衝突するファイル（マージした
    ツリーを求めなかったときは None）。"""

    in_the_way: list[str]
    conflicted: Optional[tuple[str, ...]]


def merge_preview(g: Git, commit: str) -> MergePreview:
    """`commit` を HEAD へマージした結果が書き込むパスと重なる未追跡のファイル（ignored を含む）と、衝突するファイル。`g` は最上位で起動する。

    片側のディレクトリの改名で、マージした結果は `commit` に無いパスへも書き込む。メモリの上でマージしたツリー（衝突したファイルも
    作業場所へ書かれる名前で入る）と HEAD の差から求めるので、その書き込み先を含み、マージが変えないパスは含まない。
    未追跡のファイルが無ければマージしたツリーを求めない。
    """
    untracked = untracked_paths(g)
    if not untracked:
        return MergePreview([], None)
    # 衝突で別名になるファイルの名前（`<パス>~HEAD` など）に渡した名前が入るので、`git merge` と同じ `HEAD` と SHA を渡す
    tree, conflicted = merged_tree(g, "HEAD", commit)
    written = nul_paths(g.diff_between("HEAD", tree, "--name-only", "-z", "--no-renames", "--diff-filter=d"))
    return MergePreview(_overlapping(g, untracked, written), conflicted)


def _overlapping(g: Git, untracked: list[str], written: list[str]) -> list[str]:
    """`untracked` のうち、`written` のパスかその親子のパスと重なるもの（`untracked` の順）。

    末尾が `/` の入れ子のリポジトリは、その下へ書き込むパスとも重なる。大文字小文字か文字の正規化だけが違う名前は、
    ファイルシステムの上で同じ場所を指すときだけ重なりと数える。
    """
    files = set(written)
    places = files | {d for f in files for d in _parents(f)}
    spellings: dict[str, list[str]] = {}
    for name in places:
        spellings.setdefault(_folded(name), []).append(name)

    def hit(path: str, among: set[str]) -> bool:
        if path in among:
            return True
        key = _folded(path)
        return key in spellings and any(name in among and _same_file_on_disk(g, name, path) for name in spellings[key])

    found = []
    for path in untracked:
        bare = path.rstrip("/")
        if hit(bare, places) or any(hit(parent, files) for parent in _parents(bare)):
            found.append(path)
    return found


def _parents(path: str) -> list[str]:
    """`path` の親のディレクトリ（根に近い順。`a/b/c` なら `a` と `a/b`）。"""
    parts = path.split("/")
    return ["/".join(parts[:i]) for i in range(1, len(parts))]


def _folded(path: str) -> str:
    """大文字小文字と文字の正規化（NFC・NFD）の違いを除いた名前。"""
    return unicodedata.normalize("NFC", path).casefold()


def _same_file_on_disk(g: Git, a: str, b: str) -> bool:
    """`a` と `b` がファイルシステムの上で同じ場所にあるか（名前を区別しない作業場所で真になる）。どちらかが無ければ偽。"""
    try:
        return os.path.samestat(os.lstat(g.workdir() / a), os.lstat(g.workdir() / b))
    except OSError:  # noqa: NDF401 ファイル: 書き込むパスの綴りで見つからなければ、別の場所へ新しく作られる
        return False
