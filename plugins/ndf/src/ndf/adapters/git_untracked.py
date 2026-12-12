"""未追跡のファイルと、コミットが追跡するパスとの重なりを読む（`ndf.adapters.git` の行数の上限のため分けた）。"""

from __future__ import annotations

from typing import Optional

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
    return _overlapping(untracked, changed)


def untracked_under_merge(g: Git, commit: str) -> list[str]:
    """未追跡のファイル（ignored を含む）のうち、`commit` を HEAD へマージした結果が書き込むパスと重なるもの。

    片側のディレクトリの改名で、マージした結果は `commit` に無いパスへも書き込む。メモリの上でマージしたツリー（衝突したファイルも
    作業場所へ書かれる名前で入る）と HEAD の差から求めるので、その書き込み先を含み、マージが変えないパスは含まない。
    未追跡のファイルが無ければマージしたツリーを求めない。
    """
    untracked = untracked_paths(g)
    if not untracked:
        return []
    # 衝突で別名になるファイルの名前（`<パス>~HEAD` など）に渡した名前が入るので、`git merge` と同じ `HEAD` と SHA を渡す
    tree, _ = merged_tree(g, "HEAD", commit)
    return _overlapping(untracked, nul_paths(g.diff_between("HEAD", tree, "--name-only", "-z", "--no-renames", "--diff-filter=d")))


def _overlapping(untracked: list[str], written: list[str]) -> list[str]:
    """`untracked` のうち、`written` のパスかその親子のパスと重なるもの（`untracked` の順）。"""
    files = set(written)
    dirs = {d for f in files for d in _parents(f)}
    return [p for p in untracked if _clashes(p, files, dirs)]


def _parents(path: str) -> list[str]:
    """`path` の親のディレクトリ（根に近い順。`a/b/c` なら `a` と `a/b`）。"""
    parts = path.split("/")
    return ["/".join(parts[:i]) for i in range(1, len(parts))]


def _clashes(path: str, files: set[str], dirs: set[str]) -> bool:
    """`path` が追跡されるファイルかディレクトリと同じか、追跡されるファイルを親に持つか。"""
    return path in files or path in dirs or any(p in files for p in _parents(path))
